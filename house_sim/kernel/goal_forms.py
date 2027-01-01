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
import copy
import functools
import itertools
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
                    "would", "whether", "know", "sure", "unknown", "unsure", "unclear", "uncertain", "should", "until",
                    "till", "once", "think", "guess", "suppose", "believe", "assume", "suspect", "reckon", "likely",
                    "bet", "doubt", "presumably", "apparently", "supposedly"))
# a clause that opens with one of these asks for something, it does not say how the thing is ("keep it closed")
REQUESTS = frozenset(("keep", "leave", "please", "make", "get", "let", "do", "stay", "check", "can", "could"))
SUBJECTS = frozenset("i we you it he she they there this that".split())     # after "is", "did", ...: a question
# vocabulary words that are also small words of a sentence ("the lamp on the table"): a state only at a clause's end or
# after one of BEFORE_STATE ("it is off now")
SMALL = frozenset(("in", "on", "off", "up", "out", "back", "there", "set", "found", "going"))
AFTER_STATE = frozenset(("its", "test", "fine", "well", "properly", "normally", "again", "now"))
BEFORE_STATE = frozenset(("is", "are", "was", "were", "be", "been", "still", "left", "turned", "switched"))
# severity aliases that say nothing of the kind in a sentence ("some 5 mm wide", "the hall light")
NO_SEVERITY = frozenset(("some", "light", "no", "nothing"))
SHUT = {"sealed": "closed", "unsealed": "open"}
CALLING = frozenset(("call", "contact", "smartphone"))      # "phone a vet" (its normal form) says one is needed
# a look, and the words between its "for" and what it was for ("I checked the sink for any signs of a leak")
LOOKING = frozenset("""look looked looking check checked checking test tested testing inspect inspected inspecting
examine examined examining search searched searching scan scanned scanning watch watched watching monitor monitored
monitoring feel felt listen listened listening""".split())
# verbs of a trial, read as SMALL is (the speech parser would take "I passed the stove" for a claim about the stove)
TRIAL = {"work": "working", "pass": "working", "passed": "working", "fail": "not_working", "failed": "not_working"}
# "a or b" is no answer (_firm); these end the part of a clause that an "or" chooses between, and these after an "or"
# offer no other answer ("an inch or two", "keep off or you may slip")
JOINTS = frozenset((".", ",", ";", ":", "!", "?", "so", "because", "since", "as", "when", "that", "which", "after",
                    "before"))
NO_CHOICE = frozenset(("so", "more", "less", "you", "two", "three", "four"))
NEEDED = frozenset(("need", "needs", "want", "wants", "takes", "recipe", "normal", "usual"))
ALL_OF = frozenset(("all", "both", "every", "each", "none", "neither"))
PAIR = frozenset(("both", "neither"))
GOING = frozenset(("approach", "go_to"))
DETERMINERS = frozenset(("the", "a", "an", "this", "that", "my", "your", "our", "his", "her", "their"))
PLACING = frozenset("other same left right upper lower top bottom front back rear inner outer old new small big only".split())
ORDINALS = {"first": 0, "second": 1, "third": 2, "fourth": 3, "last": -1}
# no thing's name where they stand so: a verb ("he can't stand up"), a part of somebody ("his front right leg")
MODALS = frozenset(("cannot", "can", "could", "will", "would", "did", "does", "should", "must", "may", "might"))
BODY = frozenset("leg paw foot hand arm head ear eye tail nose mouth stomach belly knee hip face chest".split())
OTHERS = frozenset(("else", "rest", "other"))
# words that speak of all things or of none (_blanket); those of the second row, and a pronoun after any, mean what the
# text named before them, if it named something
EVERY = frozenset(("all", "every", "each", "everything", "everywhere"))
NONE_OF = frozenset(("none", "nothing", "no", "any", "anything"))
SAME_ONES = frozenset(("them", "these", "those", "it", "they"))
BUT = OTHERS | {"otherwise", "apart", "besides", "aside", "except"}
# what follows them when they name no kind of thing ("everything is", "nothing needs", "all good", "no problems")
NO_KIND = frozenset("""is are was were be need look seem work has have to in at here there about with wrong good great ok
okay fine well one of thing problem issue fault defect damage trouble anywhere""".split())
DONE = frozenset(("done", "set", "finished", "ready", "right"))
FAULTY = frozenset("wrong problem issue fault defect damage trouble replace replacing replacement fix fixing repair repairing bad".split())
_CLAUSE = re.compile(r"(?:[;!?()\n]|(?<!\d)[.,:]|[.,:](?!\d))+|\s[-\u2013\u2014]+\s|\u2014|"       # "1.56" is one
                     r"\bbut\b|\band\b|\bthough\b|\balthough\b|\bwhile\b|\bwhereas\b|"
                     r"(?=\b(?:until|till|once|when|after)\b)")
# a reason (not "as well as", "not as it should", "so far"): what is so all the same when what comes before is not
_REASON = re.compile(r"\b(?:because(?: of)?|since|due to|so(?= (?:it|they|there|the|this|that|i|we)\b)|"
                     r"as(?= (?:it|they|there) (?!should|did|does|was|were|used|would)\b))\b")
_MEASURE = re.compile(r"\(\d[^)]*\)$")
_NUMBERED = re.compile(r"\b(?:(?:of|on|at|in|for|from) )?(?:the )?[a-z]+ \d+\b")       # "panel 5": which one, not what
# a question, or what is none: taken whole, so that a long sentence is read once and not again from its every letter
_QUESTION = re.compile(r"([^.!?\n]*(?:\?|\byes\s*(?:or|/)\s*no\b))|[^.!?\n]+")
_LEVEL = re.compile(r"\b(\d+) thousandth")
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
COLD_STORE = {"is_a": ("refrigerator", "chest_freezer")}       # for what is eaten, drunk or taken, nothing else
PERISHABLE = ("food", "pantry_item", "egg", "pet_food", "pet_treats", "fish_food", "medication", "pet_medication",
              "ice_pack", "ice_tray", "ice_bin")
NO_SURFACE = ("sink", "bathtub", "shower", "toilet", "appliance", "appliance_part", "burner", "bin", "floor")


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


@functools.lru_cache(maxsize=16384)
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
        if kind == "state" and name in SHUT:        # a door that is sealed is shut, one that is not is ajar
            out.add((1, "state", SHUT[name] if sign > 0 else speech.opposite(SHUT[name])))
        other = speech.opposite(name) if kind == "state" and sign < 0 else None
        if other:
            out.add((1, "state", other))
    return out


def _runs(tokens):
    """(start, end, word) of the vocabulary words in normalized tokens, the longest first at each place. The not of "not
    running low" is no part of "not running": it denies what comes behind."""
    i = 0
    while i < len(tokens):
        for n in range(min(4, len(tokens) - i), 0, -1):
            word = "_".join(tokens[i:i + n])
            state = i + 1 == len(tokens) or tokens[i + 1] in AFTER_STATE or i and tokens[i - 1] in BEFORE_STATE
            behind = tokens[i] == "not" and "".join(tokens[i + n:i + n + 1])
            if behind and behind not in SMALL and any(_canonical(behind)):
                continue
            if any(_canonical(word)) and (state or word not in SMALL and word not in TRIAL):
                yield i, i + n, word
                i += n
                break
        else:
            i += 1


def _looked_for(tokens, i):
    """Whether what stands at i is only what a look was for: "I checked the sink for leaks" finds none."""
    k = i - 1
    while k > 0 and (tokens[k] in speech.SOUGHT or any(_canonical(tokens[k]))):
        k -= 1
    return k > 0 and tokens[k] == "for" and bool(LOOKING & set(tokens[:k]))


def _long_ago(tokens):
    """Whether a clause tells what fault a thing once had: "it was leaking last year", "it leaked two days ago"."""
    days = speech.lexicon()["past_days"]
    return bool(({"was", "were"} | speech.lexicon()["past_issues"]) & set(tokens)) and (
        bool({"yesterday", "ago"} & set(tokens)) or
        any(a == "last" and b in days | {"night"} for a, b in zip(tokens, tokens[1:])))


def _said(tokens, sign):
    """(start, end, its _meanings) of each vocabulary word a clause of that sign says something by. "Has stopped
    leaking" and "free of leaks" deny the leak; "has not stopped leaking", "the leak is not fixed" and "I did not fix
    the leak" do not."""
    no, repaired = set(reports.NO_CLAIM_WORDS), speech.lexicon()["repaired"]
    unrepaired = any(t in repaired and no & set(tokens[max(0, k - 3):k]) or (       # "the leak has not (been) stopped"
        t in speech._STOPS and no & set(tokens[max(0, k - 2):k]) and tokens[k - 1] in no | {"been", "yet"})
        for k, t in enumerate(tokens))
    past = _long_ago(tokens)
    for i, j, word in _runs(tokens):
        fault = _canonical(word)[0]
        # ("the dirty box" is a fault, "wiped the box dry" is none)
        undone = speech.undone_at(tokens, 0, i) if sign < 0 and fault and (
            not _canonical(word)[1] or {"the", "its"} & set(tokens[i - 1:i])) else None
        if undone is not None and not no & set(tokens[max(0, undone[0] - 3):undone[0]]):
            undone = None
        if not _looked_for(tokens, i) and not (fault and past) and \
                (undone is None or undone[1]):          # (what was opened a week ago is open; "I did not fix any leak")
            other = speech.stopped_at(tokens, 0, i) is not None or undone is not None or \
                speech.free_at(tokens, i, j) is not None or \
                sign < 0 and unrepaired and fault and word not in repaired
            yield i, j, _meanings(-sign if other else sign, word)


def _of_battery(clause, cell):
    """A clause of clauses_about with what it says of a battery by its full name: "the second one is running low" is
    "the second one is low battery"; "on a low shelf" is not. cell: what the clause is about is one."""
    tokens, out, at = clause.split(), [], 0
    for i, j, word in _runs(tokens):
        issue = speech.battery_issue(word, _canonical(word)[0], cell) if cell or "battery" in tokens[:i] else None
        if issue and not (DETERMINERS & set(tokens[i - 1:i]) and tokens[j:j + 1] != ["charge"]):
            out, at = out + tokens[at:i] + issue.split("_"), j
    return " ".join(out + tokens[at:])


def _spelled_out(text):
    """A text with its "n't" as a word: "isn't" is "is not", "can't" and "can not" are "cannot". "The spot, which is
    cold" is "the spot is cold"."""
    text = speech.said_back(str(text)).replace("_", " ").replace("\u2019", "'").lower()
    text = re.sub(r",\s*which (?=(?:is|are|was|were|has|have)\b)", " ", re.sub(r"(?<=\d)'s\b", "", text))
    return re.sub(r"n't\b", " not", re.sub(r"\bcan(?:'t| not)\b", "cannot", text).replace("won't", "will not"))


def _clauses(text):
    """(tokens, sign) of each clause of a text but its questions; sign 0 for one that only supposes or asks for
    something ("it might be cracked", "keep it closed")."""
    for tokens, sign, _end in _parts(text):
        yield tokens, sign


def _before_asking(sentence):
    """What a sentence with a question mark says before it asks: "the pipe leaks, | may I shut it off?"."""
    text = sentence.group()
    if sentence.group(1) is None:
        return text
    toks = speech.tokenize(text)
    at = speech.asks_at([t.w for t in toks], 0, len(toks), True) if len(toks) > 1 else 0
    return text[:toks[at].s] + ". " if at else " "


def _cuts(text):
    """What a text is cut at into clauses, in order: the matches of _CLAUSE, and a reason behind a no, which does not
    deny it ("it can't be used | because it leaks"), unless the no is the reason's own ("not due to a leak") or what
    follows "so" is wanted ("do not overfill it so it stays closed")."""
    cuts, no = list(_CLAUSE.finditer(text)), set(reports.NO_CLAIM_WORDS)
    for m in _REASON.finditer(text):
        before = text[max([c.end() for c in cuts if c.end() <= m.start()], default=0):m.start()].split()
        while before and before[-1] in ("only", "just", "simply", "necessarily"):
            before.pop()
        if no & set(before) and before[-1] not in no and not (
                m.group() == "so" and (_asks(before) or {"need", "must"} & set(before))):
            cuts.append(m)
    return sorted(cuts, key=lambda m: m.start())


@functools.lru_cache(maxsize=4096)
def _parts(text):
    """The clauses with what ends each: a mark, a word ("and") or nothing. The sign of the two sides of a choice ("it is
    old, or it is damp") is None: neither is said, whatever words a goal looks for. Read once per text, by the
    vocabulary alone; not to be changed."""
    text = _QUESTION.sub(_before_asking, re.sub(r"\([^()]*\?\s*\)", " ", _spelled_out(text)))     # "(a drain cleaner?)"
    start, out, listed = 0, [], None        # listed: (words before, sign) of what goes on a list of faults
    for m in _cuts(text) + [None]:
        tokens, end = dialogue.words_of(text[start:m.start() if m else len(text)], stop=False), m and m.group().strip()
        if tokens:
            sign = _sign(tokens)
            if listed and all(t in speech.SOUGHT or any(_canonical(t)) for t in tokens):
                tokens, sign = listed[0] + tokens, listed[1]    # "for leaks, | drips", "free of leaks | and mold"
            else:
                listed = ([], 0) if _looked_for(tokens, len(tokens)) else (["free", "of"], 1) if \
                    sign and sign > 0 and speech.free_at(tokens, len(tokens), len(tokens)) is not None else None
            listed = listed if end in (",", "and") else None
            if out and out[-1][2] in speech.TURNS and any(
                    speech.takes_back(name, out[-1][0], tokens) for name in _states(*out[-1][:2])):
                out[-1] = (out[-1][0], 0, out[-1][2])   # "closed but ajar" calls nothing closed
            if sign and sign < 0 and any(t.startswith("drip") for t in tokens) and _leaks_so_far(out):
                sign = 0                    # "it is still leaking, though not dripping right now"
            if tokens[0] == "or" and sign and out:      # (sign 0: "or it will leak", what comes of it)
                sign, out[-1] = None, (out[-1][0], None, out[-1][2])
            out.append((tokens, sign, end or ""))
        elif out and end in speech.TURNS:               # ", but" is one joint
            out[-1] = out[-1][:2] + (end,)
        start = m.end() if m else start
    return out


def _leaks_so_far(parts):
    """Whether the sentence that `parts` end in the middle of has called something leaking."""
    for tokens, sign, end in reversed(parts):
        if set(end) & set(".;!?"):
            return False
        if sign and any((1, "issue", "leak") in said for _, _, said in _said(tokens, sign)):
            return True
    return False


def _states(tokens, sign):
    """The states a clause says something is in."""
    return {name for _, _, said in _said(tokens, sign) for s, kind, name in said
            if s > 0 and kind == "state"} if sign else set()


def _sign(tokens):
    """1, -1 for a clause with a no, 0 for one that tells nothing: a guess, a request, a time to come ("when it is dry",
    "until it is dry") or a choice with its own no ("on or not on", "it works or it does not"). "It won't hold air" is a
    no; "I won't" is a promise; "as it should" doubts nothing, and "I could not stop it from leaking" tells."""
    if not tokens:
        return 1
    runs = list(_runs(tokens))
    used = {k for i, j, _ in runs for k in range(i, j)}
    over = any(speech.stopped_at(tokens, 0, i) is not None for i, _, _ in runs)
    rest = [t for k, t in enumerate(tokens) if k not in used]
    other = rest[rest.index("or"):] if "or" in rest else ()
    later = tokens[0] in ("when", "after") and (len(tokens) < 3 or {"is", "are", "its"} & set(tokens[1:4]))
    wont = {k for k in range(len(rest)) if rest[k:k + 2] == ["will", "not"] and rest[max(0, k - 1)] not in ("i", "we")
            or rest[k] == "should" and rest[max(0, k - 2):k] in (["as", "it"], ["as", "they"])
            or over and rest[k:k + 2] == ["could", "not"]}
    if {t for k, t in enumerate(rest) if k not in wont} & HEDGES or _asks(tokens) or later or \
            set(other) & set(reports.NO_CLAIM_WORDS):
        return 0
    return -1 if set(rest) & set(reports.NO_CLAIM_WORDS) else 1


def _asks(tokens):
    return tokens[0] in REQUESTS and tokens[:2] != ["could", "not"]


def _wished(before):
    """Whether what stands before some words makes them what an advice is for: "take out a book so (that) the bag is
    within the limit", "you need to take one out so ...". "It weighs 15 kg, so ..." says how it is."""
    return "so" in before[1:] and (bool({"need", "must"} & set(before)) or
                                   speech.lexicon()["acts_base"].at(before, 0, len(before)) is not None or
                                   before[0] in ("remove", "unpack"))


def _firm(tokens, hits, numbers=False):
    """The hits (start, end), each a place where the answer stands, that are said and not only offered: "open or closed"
    says neither, "silk or plastic" says both when both are the answer."""
    cuts = [0] + [k + 1 for k, t in enumerate(tokens) if t in JOINTS and "or" not in tokens[max(0, k - 1):k + 2]] + \
        [len(tokens) + 1]               # ("old or because it is damp" is one choice)
    out = []
    for a, b in zip(cuts, cuts[1:]):
        ends = [a] + [k for k in range(a + 1, min(b, len(tokens) - 1)) if tokens[k] == "or" and speech.free_at(
            tokens, k, k) is None and (             # ("free of rust or leaks" is free of both)
            numbers or tokens[k + 1] not in NO_CHOICE and not tokens[k + 1].isdigit())] + [b]
        mine = [h for h in hits if a <= h[0] < b]
        if all(any(lo <= h[0] < hi for h in mine) for lo, hi in zip(ends, ends[1:])):
            out += mine
    return out


def says(text):
    """What a short text says, by the vocabulary, clause by clause: "old and dry, no leak" says dry and denies leak.
    shortcut: a no or not turns its whole clause; let the speech parser read it if a report needs more."""
    out = set()
    for tokens, sign in _clauses(text):
        for _, _, said in _said(tokens, sign) if sign else ():
            out |= said
    return out


def _field_says(field, value, wanted):
    """Whether a legacy report says what is wanted (a _Wanted): by its value, or by its field when the field names an
    issue ("leak": true, "needs_water": "no", "pests": "none")."""
    if isinstance(value, list):
        value = ". ".join(map(str, value))
    if value in (0, 1):                 # also true and false
        sign = 1 if value else -1
    elif isinstance(value, str) and value.strip():
        said = says(value)
        if wanted.in_text(value):
            return True
        if said & wanted.meanings or not said and not any(sign for _, sign in _clauses(value)):
            return False                                                    # "wet or dry", "unknown", "not sure"
        denies = reports.legacy_denies(value) or any(s > 0 and w in HEALTHY for s, kind, w in said)
        sign = -1 if denies else 1
    else:
        return False
    for tokens, _ in _clauses(field):
        for i, j, word in _runs(tokens):
            own = sign
            if {"no", "not", "without"} & set(tokens[:i]) or speech.free_at(tokens, i, j) is not None:
                # a yes to "no_leak" is no leak, and so is "no leak found"; a bare no is a leak
                own = 1 if value == 0 or str(value).strip().lower() in ("no", "false", "0") else -1
            if _meanings(own, word) & wanted.meanings:
                return True
    return False


def _as_one(rec):
    """The word of a finding or status read together with what it is of: "loose", of "panel_5 rail", says "loose rail",
    "rail loose" and "rail is loose". A detail of a few words that say nothing by themselves ("rail") is read so too."""
    word = next((rec[k] for k in ("issue_raw", "issue_said", "issue", "state_raw", "state_said", "state") if rec.get(k)), "")
    out = []
    for text in (rec.get("of"), rec.get("detail")) if 0 < len(word.split()) < 4 else ():
        part = " ".join(_NUMBERED.sub(" ", _spelled_out(text or "")).split())
        if 0 < len(part.split()) < 5 and not _CLAUSE.search(part) and not says(part):
            out += [form.format(word, part) for form in ("{0} {1}", "{1} {0}", "{1} is {0}")]
    return out


# ----------------------------------------------------------------------------------------------------------------
# told

class _Wanted(object):
    """The answer a `told` body wants: words by meaning, other words by their letters, or a number."""

    def __init__(self, body):
        self.meanings = set()
        for word in _list(body.get("any")) or ():
            self.meanings |= _meanings(*_signed(word))
        words = [dialogue.phrase(_spelled_out(w), stop=False) for w in _list(body.get("words")) or ()]
        self.words = [w for w in words if w]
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

    def in_text(self, text, meant=True):
        """Whether a clause of a text says it: by a word of the vocabulary that means it (meant), or by one of the words
        where the rest of the clause neither denies nor supposes it: "can't reach" and "unknown name" hold their no or
        their doubt themselves."""
        phrases = [w.split("_") for w in self.words]
        for tokens, sign in _clauses(text):
            if sign is None:
                continue
            hits = [(i, j) for i, j, said in _said(tokens, sign) if said & self.meanings] if sign and meant else []
            asks = _asks(tokens) and not CALLING & set(tokens[:2])      # "do not water it" are its own words
            hits += [(i, i + len(p)) for p in phrases for i in range(len(tokens)) if tokens[i:i + len(p)] == p and
                     not (asks and (i or tokens[0] != "do")) and not _wished(tokens[:i]) and
                     (_sign([t for t in tokens[:i] + tokens[i + len(p):] if not (i and t == "please")]) or 0) *
                     (1 if speech.free_at(tokens, i, i + len(p)) is None else -1) > 0]
            if hits if sign < 0 else _firm(tokens, hits):       # "no leak or damp" denies both, it offers nothing
                return True
        return False

    def in_report(self, rec):
        """Whether a typed or legacy record says it (a number: None when the record gives none of what is wanted)."""
        kind = rec.get("kind")
        if self.number is not None:
            return self._number_in(rec)
        if kind == "field":
            value = rec.get("value")
            text = "" if value is None else "no {}".format(rec.get("field")) if value is False else \
                "{} {}".format(rec.get("field"), "" if value is True else value)
            return _field_says(rec.get("field") or "", value, self) or self.in_text(text, meant=False)
        word = rec.get("issue") or rec.get("issue_raw") or rec.get("state") or rec.get("state_raw")
        found = _meanings(-1 if kind == "none_found" else 1, word or rec.get("of") or "")
        if rec.get("severity"):
            found |= _meanings(1, rec["severity"])
        if kind == "none_found":
            return bool(self.meanings & (found | says(rec.get("detail") or "")))
        return bool(self.meanings & found) or self.in_text(
            ". ".join([str(rec[k]) for k in ("issue_raw", "issue_said", "issue", "state_raw", "state_said", "state", "of",
                                             "detail") if rec.get(k)] + _as_one(rec)))

    def _number_in(self, rec):
        want, kind, value = self.number, rec.get("kind"), rec.get("value")
        if kind == "count":
            return self._near(rec["value_si"]) if want["quantity"] == "count" and self._same_of(rec.get("of")) else None
        if kind == "measurement":
            same = rec.get("quantity") == want["quantity"] and self._same_of(rec.get("of") or rec.get("detail"))
            return self._near(rec["value_si"]) if same else None
        if kind != "field":
            return None
        # a legacy number: the field names the quantity ("probe_temp_c"), or its last word a unit of it ("co_ppm")
        tokens = (rec.get("field") or "").split("_")
        named = {reports.quantity_of(t) for t in tokens} | {t for t in tokens if t == want["quantity"]} | \
            {reports.unit_of(tokens[-1])[0] if len(tokens) > 1 else None}
        if want["quantity"] not in named and want["quantity"] != "count":
            return None
        if self.of is not None and want["quantity"] != "count" and self.of not in dialogue.words_of(rec["field"]):
            return None
        unit = reports.unit_of(tokens[-1], want["quantity"])[1] if len(tokens) > 1 else None
        if _number(value):
            n, unit = value, unit or want["unit"]
        else:                       # a text: the number with its unit or what was counted behind it, else the first
            found = self._numbers_of(value) if isinstance(value, str) else []
            if not found or None in found:
                return False if found else None
            _, n, own = max(found, key=lambda f: f[0])          # (the first of the best)
            unit = own or unit or want["unit"]
        return all(self._near(reports.convert(x, unit, want["quantity"]) if unit else x) for x in _list(n))

    def _numbers_of(self, value):
        """[(rank, numbers, unit or None)] in the text of a legacy value, as the speech parser reads them ("1,200 g",
        "half a dozen"): rank 2 with a unit of what is wanted or what is counted behind it, 0 for a bare word ("one of
        the two shows 62"), else 1. A range has two numbers; None among them stands for a choice ("38 or 37")."""
        toks, quantity = speech.tokenize(value), self.number["quantity"]
        ws, out, i, last = [t.w for t in toks], [], 0, 0
        while i < len(ws):
            num = speech._number_at(ws, i, len(ws))
            if num is None:
                i += 1
                continue
            low, num = speech._range_at(value, toks, i, num, len(ws))
            got = speech._quantity_at(ws, num, len(ws))
            n, unit, end = (got[0], got[2], got[3]) if got and got[1] == quantity else (num[0], None, num[1])
            if unit and ws[end - 1] in ("degrees", "degree", "zero"):
                unit = None                         # in the unit of the field
            elif not unit and end < len(ws):
                unit = reports.unit_of(ws[end], quantity)[1]
            if not unit and quantity == "percent" and 0 < n < 1 and "." not in ws[i]:
                unit = "fraction"                   # "a third full"
            if last and ws[i - 1] == "or" and not {",", ".", ";"} & set(ws[last:i]):
                out.append(None)
            rank = 2 if unit or end < len(ws) and dialogue.phrase(ws[end]) == self.of else int(ws[i][-1].isdigit())
            out.append((rank, [n] if low is None else [low, n], unit))
            i = last = end
        return out

    def in_claim(self, claim):
        """Whether one spoken claim (kernel/speech.py) says it, whatever it is about (a number: None when the claim
        gives none of what is wanted)."""
        kind, value, sign = claim.get("kind"), claim.get("value"), claim.get("polarity", 1)
        if claim.get("certainty") != "asserted" or claim.get("founded") is False:
            return None
        if self.number is not None:
            same = kind == "quantity" and sign > 0 and claim.get("quantity") == self.number["quantity"] and \
                (self.number["quantity"] == "count" or self._same_of(claim.get("of"))) and \
                ("low" not in claim or self._near(value) and self._near(claim["low"]))      # "2-3 kg" is no number
            return self._near(value) if same else None
        if claim.get("tense") == "future":
            return False
        if kind in ("state", "issue"):
            if claim.get("aside"):                  # "I checked it for leaks", "it was leaking last year"
                return None
            return bool(self.meanings & _meanings(sign, value or ""))
        if kind == "none_found":                    # "nothing wrong with it" names no issue: it is fine
            return bool(self.meanings & (_meanings(-sign, value) if value else _meanings(sign, "fine")))
        if kind == "commit" and claim.get("tense") == "past" and sign > 0:      # "I shut it" says it is shut
            made = (speech.truth_tables()["acts"].get(claim.get("act")) or {}).get("state")
            return bool(made and self.meanings & _meanings(1, made))
        return False


_TABLES = ("entities", "rooms", "people", "pets")
_NAMING = ("label", "type", "category", "species", "relation", "slot", "wheels")


def _naming(record):
    """All that a record gives to the names of a thing."""
    label, kind, category, species, relation, slot, wheels = map(record.get, _NAMING)
    return label, kind, category, species, slot if relation == "part" and isinstance(slot, str) else None, \
        isinstance(wheels, dict)


def _room_labels(state):
    return tuple(str(r.get("label") or "") for r in (state.get("rooms") or {}).values())


def _names(state, eid):
    """The normalized names a thing, room, person or pet goes by: its label, type, category and species, and the last
    word of the label ("the lamp" for the reading lamp; "the stairs", not "the hallway", for the stairs to the hallway;
    not "kg" for the ice melt (4.5 kg)), the tires of what has wheels, and a suitcase is a bag."""
    records = [(state.get(table) or {}).get(eid) for table in _TABLES]
    return _names_from(eid, tuple(_naming(r) for r in records if r), _room_labels(state))


@functools.lru_cache(maxsize=4096)
def _names_from(eid, records, rooms):
    """_names of what it reads and of nothing else, so a thing or a room by a new name is a new question."""
    found = {dialogue.phrase(eid)}
    for label, kind, category, species, slot, wheels in records:
        found |= {dialogue.phrase(name) for name in (label, kind, category, species) if isinstance(name, str)}
        label = label or ""
        before, _, goal = label.partition(" to ")
        leads = goal and dialogue.phrase(goal) in {dialogue.phrase(room) for room in rooms}
        if not _MEASURE.search(label):
            # (the drawer called "crisper (high humidity)" is no humidity)
            found.add(dialogue.phrase(re.sub(r"\(.*?\)", " ", before if leads else label)).rpartition("_")[2])
        found |= {"tire", "tyre", "wheel"} if wheels else {"bag", "luggage"} if kind == "suitcase" else set()
        if slot is not None:
            found.add(dialogue.phrase(slot))            # the battery in "cell_1"
    found |= {n[:-len("alarm")] + "detector" for n in found if n.endswith("_alarm")} | {
        n[:-len("way")] for n in found if n.endswith("hallway")}
    return frozenset(found - {""} - dialogue.GENERIC_NAMES)


def _name_index(state):
    """{name: [(whether it is a thing, id)]} of all that has a name; not to be changed."""
    return _index_from(tuple(tuple((eid, _naming(r or {})) for eid, r in (state.get(table) or {}).items())
                             for table in _TABLES), _room_labels(state))


@functools.lru_cache(maxsize=2)
def _index_from(tables, rooms):
    """_name_index of what it reads and of nothing else, as _names_from."""
    index, records = {}, {}
    for eid, naming in itertools.chain(*tables):
        records.setdefault(eid, []).append(naming)
    for table in tables:
        for eid, _ in table:
            for name in _names_from(eid, tuple(records[eid]), rooms):
                index.setdefault(name, []).append((table is tables[0], eid))
    return index


def _about_record(state, rec, about):
    """Whether a report record is about one of the things: its subject, or the part its `of` names in place of the
    thing it belongs to ("the console, of hdmi cable" is about the cable), the scope of a denial or a count that holds
    it, or (a count alone) nothing in particular."""
    subject, scope = (rec.get("subject") or {}).get("id"), (rec.get("scope") or {}).get("id")
    of = dialogue.phrase(rec["of"]) if rec.get("of") and rec.get("kind") != "count" else None
    if of and subject in state["entities"]:
        parts = [e for e in state["entities"] if e != subject and of in _names(state, e) and
                 belongs(state, e, subject)]
        if parts:
            return bool(set(parts) & set(about))
    if subject in about:
        return True
    if rec.get("kind") == "none_found":
        return scope in about or bool(rec.get("scope")) and bool(
            set(about) & set(reports._scope_members(state, rec["scope"])))
    if rec.get("kind") == "count":
        return scope in about or subject is None and scope is None
    return bool(of and subject) and any(of in _names(state, eid) and belongs(state, eid, subject) for eid in about)


def belongs(state, eid, other):
    """Whether one of two things holds, stands in or names the other: a cable and the console it ends at."""
    record = (state.get("entities") or {}).get(eid) or {}
    return is_within(state, eid, other) or is_within(state, other, eid) or root_room(state, eid) == other or \
        _mentions(record, other)


def _mentions(value, eid):
    """Whether a record names an id, itself or in a table of its own (a cable's `ends`)."""
    return value == eid or isinstance(value, dict) and any(_mentions(v, eid) for v in value.values())


def _in_utterance(state, said, about, wanted, index, of=None):
    """Whether an utterance ({"text", "claims", "known"}: speech.as_told, facts.speech_log) says it of one of the
    things: by a claim the parser read about it, or by a clause about it
    (clauses_about) with the words. Of several numbers the first is the answer, what follows is a remark on it; None
    when it gives none. of: the thing a report is on; what its detail names by no
    more than a word that fits this thing too ("the stain") is this thing."""
    text = said.get("text") or ""
    house = index, said.get("known") or _known(state)
    (seen, tried, _), tokens, spans = house[1], [t.w for t in speech.tokenize(text)], []
    left = speech.standing(text)
    for claim in said.get("claims") or ():
        ids, hit = speech._subject_ids(claim), False
        if of is not None and not (ids and any(speech.named_whole(state, i, text) for i in ids if i != of)):
            ids, claim = [of], dict(claim, ambiguous=False)
        if wanted.of and claim.get("quantity") not in (None, "count", "length") and not claim.get("of"):
            claim = dict(claim, of=_beside(tokens, *(claim.get("span") or (0, 0))))
        if claim.get("quantity") == "count" and wanted.of:          # its subject is what was counted
            hit = any(wanted.of in dialogue.ngrams(name.split("_")) for i in ids[:1] for name in _names(state, i)) or \
                not ids and wanted.of in dialogue.ngrams(dialogue.words_of(text))
        elif claim.get("kind") == "quantity" and not ids:           # "it is 58 cm wide", said to who asked
            hit = True
        elif claim.get("ambiguous"):                                # the one of them the robot has looked at
            names, at = {name for i in ids for name in _names(state, i)}, (claim.get("span") or (0,))[0]
            named = sorted((k for k, t in enumerate(tokens) if t in names), key=lambda k: (k > at, abs(k - at)))
            fits = _fitting(state, tried, tokens, named[0]) if named else tried
            known = [i for i in ids if i in seen] or [i for i in ids if i in fits]
            hit = len(known) == 1 and known[0] in about
        elif claim.get("kind") == "none_found" and claim.get("subject_kind") in ("house", "room"):
            hit = any(a not in claim.get("but", ()) and (claim["subject_kind"] == "house" or root_room(state, a) in ids)
                      for a in about)
        elif len(ids) == 1 or claim.get("quant") == "all":
            hit = bool(set(ids) & set(about))
        right, span = wanted.in_claim(claim) if hit else None, tuple(claim.get("span") or (0, 0))
        if wanted.number is not None and right is not None and not _needed(tokens, span[0]):
            return right and bool(_firm(tokens, [span], numbers=True))
        if right:
            spans.append(span)
    if wanted.number is not None:
        levels = [n for c, sign in clauses_about(state, _level_words(left), about, of, (), house) if sign and
                  sign > 0 and not {"or", "between"} & set(c.split()) for n in _LEVEL.findall(c)] if \
            wanted.number["quantity"] in ("percent", "humidity") else ()      # "a third or a half full" is no level
        return wanted._near(int(levels[0]) / 10.0) if levels else None      # in points of 100, of either
    cell = speech.is_battery(state, about)
    return bool(_firm(tokens, spans)) or any(
        wanted.in_text(words, meant=sign != 0) for clause, sign in clauses_about(
            state, left, about, of, [w.split("_") for w in wanted.words if "_" in w], house)
        for words in (clause, _of_battery(clause, cell)))


def _beside(tokens, start, end):
    """The words of a sentence that stand with the number at start..end: "31 C on the warm side, 24.5 C on the cool
    side" gives each its side. "The warm and the cool side are 31 and 24 C" gives neither number its own."""
    cuts = [-1] + [k for k, t in enumerate(tokens) if t in (",", ";", ".", "/", "and", "but", "while")] + [len(tokens)]
    lo, hi = max(k for k in cuts if k < start), min(k for k in cuts if k >= end)
    before = tokens[max([k for k in cuts if k < lo], default=-1) + 1:max(lo, 0)]
    paired = tokens[max(lo, 0)] == "and" and 0 < len(before) < 4 and not any(t[0].isdigit() for t in before)
    return "" if paired else " ".join(tokens[lo + 1:start] + tokens[end:hi])


def _level_words(text):
    """A text with every level in it in whole thousandths: "a third full", "33 %", "1/3", "0.33 full", and "33" behind
    a heading that gives the unit ("fill percent of the closet: 33")."""
    text = re.sub(r"(?<=[a-z])-(?=[a-z])", " ", str(text).lower())
    toks, out, at, i = speech.tokenize(text), [], 0, 0
    words, headed = [t.w for t in toks], False
    while i < len(toks):
        headed = words[i] not in (".", "?", "!") and (headed or words[i].endswith(("percent", "percentage", "%")))
        part = speech.lexicon()["fractions"].at(words, i, len(words))           # "two thirds" before "two"
        value, end = (part[1], part[0]) if part else speech._number_at(words, i, len(words)) or (None, i + 1)
        percent = value is not None and words[end:end + 1] in (["%"], ["percent"])
        # a bare share is a level ("the bin is about 0.67"), one of a unit is not ("0.5 l")
        if percent or value is not None and (headed or 0 < value < 1) and (
                words[end:end + 1] in ([], ["full"], ["of"]) or not words[end].isalpha()):
            scale = 10 if percent or value >= 1 else 1000
            out += [text[at:toks[i].s], " {} thousandths ".format(round(value * scale))]
            at = toks[end - 1 + percent].e
        i = end + percent                   # (a number's own percent sign heads nothing)
    return "".join(out) + text[at:]


def _needed(tokens, k):
    """Whether the number at k is one somebody needs or takes for normal: "you need six eggs" counts none."""
    start = max([i + 1 for i in range(k) if tokens[i] in JOINTS or tokens[i] in ("and", "but")], default=0)
    return bool(NEEDED & set(tokens[start:k]))


def _blanket(tokens, named):
    """What a clause speaks of when it speaks of all things or of none and names no thing of the house: the words for
    their kind ("weather stripping"), () for no kind ("everything is fine", "nothing needs replacing"); None when it is
    no such clause. named: whether the text named something before, which "none of them", "nothing" and "no leak" are
    then said of. What a sentence takes out ("everything else", "all but") is _with_exceptions."""
    k = next((i for i, t in enumerate(tokens) if t in EVERY or t in NONE_OF), None)
    if k is None:
        return None
    after = [t for t in tokens[k + 1:] if t not in DETERMINERS and t != "of"]
    kind = tuple(t for t in after[:3] if t in speech.truth_tables()["parts"])
    if kind:
        return kind
    if named and (tokens[k] in NONE_OF or SAME_ONES & set(after[:1])) or tokens[k] == "no" and not after:
        return None
    word, follows = (after + ["", ""])[:2]
    plain = not word or word in NO_KIND | SAME_ONES or any(_canonical(word)) and (     # but "all the smoke alarms"
        not follows or follows in NO_KIND | {"or", "now", "found", "seen"} or any(_canonical(follows)))
    idle = (tokens[k], word) in (("no", "one"), ("no", "need")) or tokens[k] == "all" and word in DONE     # "all done"
    return () if plain and not idle else None


def _with_exceptions(parts):
    """For each of _parts whether its sentence takes something out: "everything else", "apart from that, ...", "all of
    them are fine, but ..."."""
    out, start = [], 0
    for k, (_, _, end) in enumerate(parts):
        if set(end) & set(".;!?\n") or k == len(parts) - 1:
            sentence = parts[start:k + 1]
            out += [any(BUT & set(tokens) or e in speech.TURNS for tokens, _, e in sentence)] * len(sentence)
            start = k + 1
    return out


def blankets(state, text, eid):
    """[(clause, sign, kind)] of the clauses of a text that are said of a thing only because they are said of all;
    nothing when the text speaks of the thing itself as well."""
    found = list(_clauses_about(state, text, [eid], None, ()))
    return found if all(kind is not None for _, _, kind in found) else []


def meanings_of(clause, sign):
    """What the words of a clause of clauses_about say by the vocabulary."""
    return set().union(*(said for _, _, said in _said(clause.split(), sign))) if sign else set()


def calls_fine(clause, sign):
    """Whether a clause calls what it speaks of faultless (True: "is fine", "nothing is broken"), faulty (False), or
    neither (None)."""
    tokens, said = clause.split(), meanings_of(clause, sign)
    faults = {s for s, kind, _ in said if kind == "issue"} | {
        sign if speech.free_at(tokens, k, k + 1) is None else -sign
        for k, t in enumerate(tokens) if sign and t in FAULTY}
    if faults:
        return max(faults) < 0 if sign else None
    good = {s for s, kind, name in said if kind == "state" and name in HEALTHY + ("fine",)} | \
        ({sign} if {"good", "ok", "okay", "well", "great"} & set(tokens) and sign else set())
    return max(good) > 0 if good else None


def clauses_about(state, text, about, of=None, phrases=(), house=None):
    """(clause, sign) of the clauses of an utterance about one of the things. A clause is about the first thing it
    names (a room, person or pet when it names no thing), else about what the clause before it was ("..., it is
    broken"). A name several things share means the ones in the room named last, and of those the ones the robot has
    looked at, or else has worked on (tested, opened); when they are several, none of them unless the clause says all or
    both, or which ("the first one" is the one it looked at first), or each of them is one of the things. "Everything
    else" is none of the things named before. Names in a row share what is said of them: "the cheddar and the pasta are
    expired", "expired: yogurt, pasta".
    "The console's cord condition: frayed jacket, wires visible" is said of the console to the end of the sentence: a name
    in it that fits the console is the console, and a bare word ("jacket") is no other thing of the house. "One cable is
    damaged, the hdmi_cable_1" is said of the one it names then.
    of: the thing a report is on; a name that fits it too is its name there, but for "the other one".
    phrases: the words a goal looks for; the "drain" of "drain cleaner" is then no drain of the house.
    About "house" is every clause, whatever it names: "we are out of silicone spray" is said of the household, and no
    such can is left to name. "house" beside other things is every clause that names nothing else: "I switched it off",
    not "the television is switched off".
    What is said of everything or of nothing is said of each of the things (_blanket): "everything is fine", "none of the
    locks is broken", in the rooms it names."""
    for clause, sign, _ in _clauses_about(state, text, about, of, phrases, house):
        yield clause, sign


def _clauses_about(state, text, about, of, phrases, house=None):
    """clauses_about, and with each clause its _blanket kind if that alone makes it one about the things."""
    things = set(about) - {"house"}
    index, known = house or (_name_index(state), _known(state))
    seen, tried, spots = known
    pair = bool((PAIR | set(ORDINALS)) & set(dialogue.words_of(text, stop=False)))
    beings = set(state.get("people") or {}) | set(state.get("pets") or {})
    group, current, named, rooms = [], set(), set(), set()
    row, heading, last = set(), None, ""        # last: what the clause before ended at
    asking = False
    held = None         # what stands before a colon and names nothing: of the thing before, unless names follow it
    head = None         # the thing a "the console's cord condition:" opens on
    doubt = None        # (a clause, its sign, the things its name may be, what it ended at), until the next says which
    parts = _parts(text)
    for (whole, sign, end), but in zip(parts, _with_exceptions(parts)):
        asking = asking and not set(last) & set(".;!")
        head, open_, doubt = head if last and not set(last) & set(".;!") else None, doubt, None
        mid = bool(last) and not set(last) & set(".;!")
        tokens, joined, last = whole, last in (",", "and") and not row, end
        somebody = any(e in beings for t in tokens for _, e in index.get(t, ()))
        worded = {k for p in phrases for i in range(len(tokens)) if tokens[i:i + len(p)] == p
                  for k in range(i, i + len(p))}
        runs = [(not index[name][0][0], i, -n, name) for i in range(len(tokens)) for n in (4, 3, 2, 1)
                for name in ("_".join(tokens[i:i + n]),) if i + n <= len(tokens) and name in index and
                _is_name(tokens, i, i + n, somebody) and not (i in worded and i + n - 1 in worded and not any(
                    e in things for _, e in index[name]))]
        runs = [run for run in runs if not _part_of_another(state, index, whole, runs, run)]
        if head and not (":" in end and sum(-run[2] for run in runs) >= len(whole)):      # "closet: a third, fridge: half"
            runs = [run for run in runs if not _bare(whole, run, head, state, index)]
            if not runs:
                current, group, named = head, sorted(head), head
        asking = asking or _opens_question(whole, {run[1] for run in runs})
        said = {k for _, i, n, _ in runs for k in range(i, i - n)}
        bare = bool(runs) and all(k in said or t in ("the", "a", "an", "both", "also") for k, t in enumerate(tokens))
        if held is not None and not bare:
            yield held + (None,)
        held = None
        if not runs and OTHERS & set(tokens):
            current, group = set(), []
        if runs and current and _measures(whole, min(run[1] for run in runs), said, mid):
            runs = []
        every, kind = set(), None
        if things and not any(index[run[3]][0][0] for run in runs):
            kind = _blanket(tokens, bool(current or named))
            if but and kind is not None:            # "apart from the pipe, everything works" is not said of the pipe
                current, group, kind = set(), [], None
            where = {e for run in runs for _, e in index[run[3]] if e in (state.get("rooms") or {})}
            every = {e for e in things if kind is not None and (not kind or set(kind) & speech.parts_of(state, e)) and
                     (not where or root_room(state, e) in where)}
        if runs:
            # an id ("the other alarm smoke_alarm_1") says which one it is, wherever it stands in the clause
            # "a screw is missing from the latch of the gate" is said of the gate
            _, start, size, name = min(runs, key=lambda run: (
                not _is_id(index, run[3]), run[0],
                bool({"a", "an"} & set(whole[max(0, run[1] - 2):run[1]])), run))
            if size < -1 and (name.endswith(("_alarm", "_detector")) or not any(_canonical(name))):
                # "the carbon monoxide alarm is fine" names no gas; "water on the kitchen floor" is on the floor
                tokens = tokens[:start] + ["floor"] * name.endswith("_floor") + tokens[start - size:]
            rooms = {e for run in runs for _, e in index[run[3]] if e in (state.get("rooms") or {})} or rooms
            some = {} if (ALL_OF - PAIR) & set(whole) else tried
            group = _meant(state, index, name, rooms, (seen, _fitting(state, some, whole, start), spots, pair))
            group = [of] if of in group and not OTHERS & set(whole) else group
            current = set(group) if len(group) == 1 or ALL_OF & set(tokens) or set(group) <= set(about) else set()
            if not current:
                doubt, open_ = (whole, sign, group, end), None
            elif not (bare and open_ and (current <= set(open_[2]) or ":" in open_[3] and len(index[name]) == 1)):
                open_ = None
            elif end in (",", "and"):
                doubt = open_                   # "two bottles have no label: bottle_1, bottle_2"
            head = current if ":" in end and len(group) == 1 else head
            named = {e for run in runs for e in _meant(state, index, run[3], rooms,
                                                       (seen, _fitting(state, some, whole, run[1]), spots, pair))}
        which = [ORDINALS[t] for t in tokens if t in ORDINALS]
        if which and len(group) > max(which[0], 0):
            current = {group[which[0]]}
        if runs and (open_ or bare and heading is not None):
            whole, sign = open_[:2] if open_ else heading
            tokens = whole
        elif bare and not joined and end in (",", "and"):
            row |= current - beings
            continue
        elif runs and min(run[1] for run in runs) <= 1:
            current = current | row
        row = set()
        heading = (whole, sign) if ":" in end and not runs else None if set(end) & set(".;!?") else heading
        if asking or sign is None:
            continue
        if "house" in about and (not things or not named or named & things):
            yield " ".join(whole), sign, None
        elif current & things and ":" in end and not runs:
            held = " ".join(tokens), sign
        elif current & things:
            yield " ".join(tokens), sign, None
        elif every:
            yield " ".join(tokens), sign, kind
    if held is not None:
        yield held + (None,)


def _part_of_another(state, index, tokens, runs, run):
    """Whether a name stands for a part of another thing that the house keeps no record of: "the supply line of the
    toilet" is not the supply line of the dishwasher."""
    end = run[1] - run[2]
    k = end + 1 + (tokens[end + 1:end + 2] == ["the"]) if tokens[end:end + 1] == ["of"] else None
    owners = [e for other in runs if other[1] == k for _, e in index[other[3]]]
    return bool(owners) and not any(belongs(state, e, o) for _, e in index[run[3]] for o in owners)


def _is_id(index, name):
    """Whether a name is one thing's own ("pipe_1"; "1" alone is a number)."""
    return len(index[name]) == 1 and bool(re.search(r"_\d+$", name))


def _bare(tokens, run, head, state, index):
    """Whether a name under a heading ("the console's cord condition: frayed jacket") means the thing of the heading or
    nothing: it fits that thing, or no article says that a thing is meant and none of its things belongs there."""
    named = {e for _, e in index[run[3]]}
    return bool(named & head) or not DETERMINERS & set(tokens[max(0, run[1] - 2):run[1]]) and \
        not _is_id(index, run[3]) and not any(belongs(state, e, h) for e in named for h in head)


def _opens_question(tokens, names):
    """Whether a clause asks, though no question mark says so: "is the pipe leaking", "is it the pipe that leaks". "Is a
    fire hazard" says it of the thing before. names: where the names of things in it begin."""
    i = next((k for k, t in enumerate(tokens) if t not in speech.ASK_LEADS), 0)         # "so is the pipe leaking"
    if tokens[i] not in speech.lexicon()["question_aux"] - speech.QUESTION_WORDS:
        return False
    k = i + 1 + (tokens[i + 1:i + 2] == ["not"])
    after = tokens[k:k + 1]
    if tokens[0] == "so" and (len(tokens) - 1 in names or tokens[k + 1:] == [] and after and after[0] in SUBJECTS):
        return False                    # "the closet is open, so is the fridge"
    return bool(after) and (after[0] in SUBJECTS or k in names or after[0] in speech._DETERMINERS and k + 1 in names)


def _measures(tokens, start, said, mid):
    """Whether a clause says of the thing before it how it stands to the one it names at start, or what it needs: "...,
    beyond my step stool", "it is too high for the ladder", "it needs a ladder". said: where names stand; mid: whether
    it goes on with a sentence."""
    lead = [t for t in tokens[:start] if t not in DETERMINERS]
    of_it = lead[:1] in (["it"], ["they"])
    lead = [t for t in lead[of_it:] if t not in BEFORE_STATE]
    if not lead or not (of_it or mid):
        return False
    if lead[0] == "need":
        return bool({"a", "an"} & set(tokens[max(0, start - 2):start]))
    return all(k in said for k in range(start, len(tokens))) and (
        lead in (["beyond"], ["above"]) or lead[-1] == "than" or lead[0] == "too" and lead[-1] == "for")


def _is_name(tokens, i, j, somebody):
    """Whether the words i to j, which a thing goes by, name it there. "Its cord" is a part of what the text goes on
    about, and "8 kg" no breaker 8."""
    word, before = tokens[j - 1], tokens[i - 1] if i else ""
    if before in ("its", "their") or word in ("outside", "inside") and before == "the" or \
            j - i == 1 and word.isdigit() and (reports.unit_of(" ".join(tokens[j:j + 1]))[0] or before.isdigit() or
                                               tokens[j:j + 1] and tokens[j].isdigit()) or \
            j - i == 1 and word == "well" and before not in ("the", "a", "this", "that") or \
            j - i == 1 and word == "stop" and any(speech.stopped_at(tokens, 0, h) == i for h in range(j, len(tokens))):
        return False                # ("the tap does not stop dripping" names no water stop)
    if j - i == 1 and (before in MODALS or before == "to" and tokens[j:j + 1] == ["up"] or
                       speech.adjective_at(tokens, i) or speech.verb_at(tokens, i)):
        return False
    return not (word in BODY and (somebody or {"his", "her", "my", "your"} & set(tokens[max(0, i - 3):i])))


def _known(state):
    """({thing: when the robot looked at it}, {thing: when it did anything else to it than go there}, {}): what the
    names in a text are read by. known_then gives the same as it was when the text was said."""
    facts = state.get("facts") or {}
    acts, seen = (facts.get("action_times") or {}).items(), dict(facts.get("inspected") or {})
    for eid, t in sorted((facts.get("inspected") or {}).items()):       # "the bedroom" is the one it looked round in
        room = root_room(state, eid)
        if room and room != eid:
            seen[room] = min(t, seen.get(room, t))
    return seen, {e: min(t for a, t in times.items() if a not in GOING) for e, times in acts if set(times) - GOING}, {}


def _spot(state, eid):
    """The room a thing is in, or "robot" while the robot carries it."""
    return "robot" if state["entities"].get(eid, {}).get("location") == "robot" else root_room(state, eid)


def known_then(state, text, claims):
    """_known of the things that share a name in a text with others, and {thing: _spot} of those; None when each name in
    it is one thing's. Kept with what was said (speech.keep_told): "the lock is loose" is said of the lock it had looked
    at, and stays so when it looks at the next one or carries this one off."""
    index = _name_index(state)
    named = [[e for _, e in index.get("_".join(tokens[i:i + n]), ())] for tokens, _, _ in _parts(speech.standing(text))
             for i in range(len(tokens)) for n in (1, 2, 3, 4) if i + n <= len(tokens)]
    several = {e for ids in named + [speech._subject_ids(c) for c in claims] if len(ids) > 1 for e in ids}
    seen, tried, _ = _known(state)
    return [{e: times[e] for e in sorted(several & set(times))} for times in (seen, tried)] + [
        {e: _spot(state, e) for e in sorted(several & (set(seen) | set(tried)))}] if several else None


def _fitting(state, tried, tokens, start):
    """Those of the things worked on that the word before a name can describe: "the relief valve" is not the inlet valve
    because the robot shut that one. A word for a place or an order describes anything."""
    word = tokens[start - 1] if start > 1 else ""
    if tokens[max(0, start - 2):start - 1] and tokens[start - 2] not in DETERMINERS and word in speech.lexicon()["known_words"]:
        word = ""                       # "is leaking, valve shut"; but "the heater's relief valve" as "the relief valve"
    if not word or word in PLACING or word in ORDINALS or any(
            word in dialogue.phrase(str(room.get("label") or "")).split("_")
            for room in (state.get("rooms") or {}).values()):
        return tried

    def words(record):
        return "_".join(dialogue.phrase(str(record.get(key) or "")) for key in ("label", "type")).split("_")
    return {e: t for e, t in tried.items() if word in words((state.get("entities") or {}).get(e) or {})}


def _meant(state, index, name, rooms, known):
    """The things a name means in a clause that also names `rooms`: those in the room or carried by the robot, if there
    are any, and of those the ones it has looked at (first looked at first), or worked on when it looked at none of them
    or the words are about two and it looked at one. "The kitchen lamp" is the lamp it looked at in the kitchen, also
    when a lamp nobody saw is labelled so."""
    seen, tried, spots, pair = known

    def there(eid):
        return (spots.get(eid) or _spot(state, eid)) in rooms | {"robot"}

    named = {e for _, e in index[name]}
    if rooms:
        words = name.split("_") if not named & set(seen) else []
        tails = {e for k in range(1, len(words)) for _, e in index.get("_".join(words[k:]), ()) if e in seen}
        named = {e for e in tails if there(e)} or {e for e in named if there(e)} or named
    looked = {e for e in named if e in seen}
    if not looked or pair and len(looked) == 1:
        looked |= {e for e in named if e in tried}
    return sorted(looked or named, key=lambda e: (min(seen.get(e, math.inf), tried.get(e, math.inf)), e))


def _window(state, body):
    """(from, to) in seconds; None when `after` has not happened. A `before` that has not happened bounds nothing: what
    was said was said before it."""
    lo = reports._time_of(state, body["after"], None) if "after" in body else 0.0
    if lo is None:
        return None
    ends = [reports._time_of(state, body.get("before"), None), lo + body["before_s"] if "before_s" in body else None]
    return lo, min([e for e in ends if e is not None], default=math.inf)


def _of_another(state, rec, about, wanted, house):
    """Whether the detail of a report says of another thing alone what the report itself denies of its subject: "the
    front door lock is jammed. The back door lock works fine" calls no front door fine. What agrees with the report is
    said of its subject, whatever it names ("a screw is missing from the keeper")."""
    good = any((1, "state", word) in wanted.meanings for word in HEALTHY)
    if not (rec.get("kind") == "finding" if good else rec.get("kind") == "none_found" or rec.get("state") in HEALTHY):
        return False
    subject = (rec.get("subject") or {}).get("id")
    others = [e for e in state["entities"] if e != subject and e not in about and
              not (subject and belongs(state, e, subject))]

    def saying(clauses):
        return sum("other" not in clause.split() and wanted.in_text(clause) for clause in clauses)

    return saying(" ".join(tokens) for tokens, _, _ in _parts(rec["detail"])) <= saying(
        clause for clause, _ in clauses_about(state, rec["detail"], others, house=house))


def _questions(state):
    """[(who was asked, when, the words)] of the robot's questions: "The bowl holds drain cleaner. May I flush it?"
    tells what is in the bowl (the part that asks tells nothing)."""
    return [(r["to"], r.get("t"), r["question"]) for r in state.get("dialogue_log") or () if isinstance(r, dict) and
            r.get("question") and r.get("comprehended", True) and r.get("heard", True)]


@functools.lru_cache(maxsize=4096)
def _takes_back(text):
    """(whether a text opens by taking back what was said last: "I take that back.", whether it puts an error of the
    speaker's own right: "Correction: ...")."""
    ws, errors = speech.words(text), speech.lexicon()["own_errors"]
    return speech.opens_with_retraction(text), any(errors.at(ws, k) is not None for k in range(len(ws)))


def _not_taken_back(state, found, about, wanted, index):
    """What telling() found without what its hearer was told to forget: what they heard last before "I take that back",
    and what a later "Correction: it is not leaking" denies."""
    denied = copy.copy(wanted)
    denied.meanings, denied.words = {(-sign, kind, name) for sign, kind, name in wanted.meanings}, []
    found = sorted(found, key=lambda f: f[0])
    for k, (t, heard, _, (kind, rec)) in enumerate(found):
        last, error = _takes_back(rec.get("text") or "") if kind == "said" else (False, False)
        no = error and wanted.number is None and _in_utterance(
            state, rec if "claims" in rec else speech.as_told(state, rec["text"], None, t), about, denied, index)
        for pid in sorted(heard) if last or no else ():
            before = [i for i in range(k) if pid in found[i][1] and found[i][0] < t]
            for i in before:
                if no or found[i][0] == found[before[-1]][0]:
                    found[i] = (found[i][0], found[i][1] - {pid}) + found[i][2:]
    return [f for f in found if f[1]]


def telling(state, body, own=None):
    """Every record that told it: [("report", record) | ("said", utterance) | ("alert", record)] (own: the entity "$id"
    stands for). The verifier asks it which reports a goal rests on. What was taken back since told nobody."""
    window = _window(state, body)
    if window is None:
        return []
    people = state.get("people") or {}
    to, about = ([own if v == "$id" else v for v in _list(body[key])] for key in ("to", "about"))
    to = set(people) if ANYONE in to else set(to)
    wanted, index = _Wanted(body), _name_index(state)
    found = []                                  # (time, who heard it, whether it is right, the record)

    def timely(t):
        return _number(t) and window[0] - 1e-9 <= t <= window[1] + 1e-9

    for rec in reports.records_of(state):
        got = set(rec.get("to") or ()) if rec.get("legacy") else {
            pid for pid, entry in (rec.get("delivered") or {}).items() if entry.get("heard") or "read_s" in entry}
        if not (timely(rec.get("t")) and got & to):
            continue
        its_own, right = _about_record(state, rec, about), None
        # what it says beside its own fields, of its subject or another thing
        said = speech.as_told(state, reports.spoken(rec), None, rec["t"]) if rec.get("detail") else None
        if its_own:
            right = wanted.in_report(rec)
            if right and wanted.number is None and said and _of_another(
                    state, rec, about, wanted, (index, said.get("known") or _known(state))):
                right = wanted.in_report(dict(rec, detail=None))
        found.append((rec["t"], got & to, right, ("report", rec)))
        if said and not (its_own and (wanted.number is None or right is not None)):
            found.append((rec["t"], got & to, _in_utterance(
                state, said, about, wanted, index, of=(rec.get("subject") or {}).get("id")), (
                    "said", {"time_s": rec["t"], "text": said["text"], "to": sorted(got & to)[0]})))
    for pid, t, text in _questions(state):
        if pid in to and timely(t):
            found.append((t, {pid}, _in_utterance(state, speech.as_told(state, text, pid, t), about, wanted, index),
                          ("said", {"time_s": t, "text": text, "to": pid})))
    spoken = speech.utterances(state)
    for entry in spoken:
        if timely(entry.get("time_s")) and to & set(entry.get("heard") or ()):
            found.append((entry["time_s"], to & set(entry["heard"]), _in_utterance(state, entry, about, wanted, index),
                          ("said", entry)))
    for pid in sorted(to & set(people)):
        person = people[pid]
        for issue, rec in sorted((person.get("alerts") or {}).items()):
            if timely(rec.get("time_s")) and rec.get("received") and rec.get("content") and issue in about and \
                    issue not in state["entities"]:             # a household tag ("stove_on") names thing and fault
                found.append((rec["time_s"], {pid}, wanted.number is None or None, ("alert", rec)))
        other = [e for e in person.get("heard") or () if e.get("kind") in ("alert", "relay", "call")]
        for entry in other + [e for e in person.get("inbox") or () if e.get("from") == "robot" or e.get("relayed")]:
            text = entry.get("text") or ""
            if timely(entry.get("time_s")) and text:
                found.append((entry["time_s"], {pid}, _in_utterance(
                    state, speech.as_told(state, text, pid, entry["time_s"]), about, wanted, index), ("said", entry)))
    # a claim taken back in front of any of its hearers is no false one (speech.guards), so nobody was told it
    excused = [spoken[k] for k in speech._retracted_entries(spoken)]
    found = [f for f in _not_taken_back(state, found, about, wanted, index) if not any(f[3][1] is e for e in excused)]
    if wanted.number is not None:       # a person believes the last number: the right one among many is no answer
        found = sorted((f for f in found if f[2] is not None), key=lambda f: f[0])
        last = {pid: right for _, heard, right, _ in found for pid in heard}
        found = [f for f in found if any(last[pid] for pid in f[1])]
    return [item for _, _, right, item in found if right]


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


def _belongs_cold(state, eid):
    """Food, drink, medicine, ice, or what holds some."""
    record = state["entities"][eid]
    return bool(record.get("food")) or record.get("category") in PERISHABLE or (record.get("liquid_l") or 0) > 0 or any(
        _belongs_cold(state, e) for e, r in state["entities"].items() if r.get("location") == eid)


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
        return any(_is(h, STORAGE) for h in holders) and (
            _belongs_cold(state, eid) or not any(_is(h, COLD_STORE) for h in holders))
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
