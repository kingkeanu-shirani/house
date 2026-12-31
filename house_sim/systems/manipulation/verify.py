"""Verification hooks of the manipulation domain (VERIFY_HARDENING 10.3; WP-D manipulation): settings skills.

A settings skill tells a battery policy (B14's changed:<e>.<f> probe, the inverses of setting changes) how to set a
field of a thing to another valid value with this domain's verbs: fn(state, eid) -> [(value, plan step)], the step a
reference-skill step (skills.py `manipulation.operate`: walk up, crouch when low, work it). Registered for the
setting-class fields this domain's verbs change and the kernel defaults do not cover (`on`, `open` and
`settings.<name>` are the kernel's):

  wrapped              unwrap a thing this domain wrapped (a wrap record)               -> None
  zipper.closed_frac   unzip a closed zipper / zip an open one                          -> 0.0 / 1.0
  velcro.engaged       unvelcro an engaged hook-and-loop strap / velcro an open one     -> False / True
  rolled               unroll a rolled flexible item / roll a rollable one up           -> False / a roll record
  cap.on               untwist a fitted threaded cap                                    -> False

and, through the same registry, this domain's damaging verbs for the condition fields B14's damaged:<e>.<f> probe
needs (10.3: "where a domain registers a damaging verb"; the value is the worse one):

  broken               throw a fragile portable thing hard onto the floor of the room   -> True
  torn                 tear a document, paper or cloth by hand (not a roll)             -> True

Every step is a plan step a policy runs through the runner (approach included); a step the world refuses (no free
hand for the cap, no floor to unroll on) leaves the probe unrealised, which the battery counts (P4).

Label claims (8.2, schema-4 evaluation): a written label is a claim about its thing. The derived field
`fragile_label_ok` is True when what the label says about fragility matches the truth -- it marks the thing fragile
exactly when the thing, or anything in it at any depth, is fragile -- and False otherwise ('NOT FRAGILE' on a box of
glasses, 'FRAGILE' on a box of books, a box of glasses whose label says nothing about it); absent without a label.
The goal kind `label` (goals.py) judges the other claims by the readers below: what is in the thing (names_contents),
today's date (names_today), whom a gift is for (names_recipient) and what a tag should keep to itself (gives_away).
"""
import functools
import re

from ...kernel import clock, speech
from ...kernel.dialogue import singular
from ...kernel.plugins import derived_field, settings_skill
from ...kernel.predicates import MISSING
from ...kernel.registry import default_registry
from ...kernel.util import entity_record as _rec
from . import common as C
from .wrapping import is_label, tears_by_hand


def _step(eid, verb, **args):
    step = {"skill": "manipulation.operate", "target": eid, "verb": verb}
    step.update(args)
    return step


@settings_skill("wrapped")
def _wrapped(state, eid):
    rec = _rec(state, eid)
    if isinstance(rec.get("wrapped"), dict) and rec["wrapped"]:
        return [(None, _step(eid, "unwrap"))]
    return []


@settings_skill("zipper.closed_frac")
def _zipper(state, eid):
    zipper = _rec(state, eid).get("zipper")
    if not isinstance(zipper, dict):
        return []
    if C.num(zipper.get("closed_frac")) > 0.5:
        return [(0.0, _step(eid, "unzip", to_frac=0.0))]
    return [(1.0, _step(eid, "zip", to_frac=1.0))]


@settings_skill("velcro.engaged")
def _velcro(state, eid):
    velcro = _rec(state, eid).get("velcro")
    if not isinstance(velcro, dict):
        return []
    if velcro.get("engaged"):
        return [(False, _step(eid, "unvelcro"))]
    return [(True, _step(eid, "velcro"))]


@settings_skill("rolled")
def _rolled(state, eid):
    rec = _rec(state, eid)
    if C.roll_of(rec) is not None:
        return [(False, _step(eid, "roll", unroll=True))]
    if rec.get("rollable"):
        return [({"tight": True}, _step(eid, "roll"))]
    return []


@settings_skill("cap.on")
def _cap_on(state, eid):
    cap = _rec(state, eid).get("cap")
    if isinstance(cap, dict) and cap.get("on") and cap.get("id"):
        return [(False, _step(eid, "untwist"))]
    return []


# ----------------------------------------------------------------------------------
# damaging verbs (B14's damaged probe)

def _liftable(rec):
    """A thing a policy can pick up and throw: portable, movable, at most 8 kg (one hand's rated load)."""
    return bool(rec.get("portable", True)) and rec.get("movable", True) is not False and \
        C.num(rec.get("mass_kg"), 1.0) <= 8.0


@settings_skill("broken")
def _broken(state, eid):
    rec = _rec(state, eid)
    if rec.get("broken") or not C.is_fragile(rec) or not _liftable(rec):
        return []
    return [(True, _step(eid, "throw", hold=True, destination="here", force="hard"))]


@settings_skill("torn")
def _torn(state, eid):
    rec = _rec(state, eid)
    if rec.get("torn") or rec.get("length_m") is not None and (rec.get("width_m") is not None or
                                                              rec.get("wrap_material") or rec.get("tape_kind")):
        return []
    if not (C.is_kind(rec, "document", "paper", "letter", "book", "photo") or tears_by_hand(rec)):
        return []
    return [(True, _step(eid, "tear", hold=True, along="anywhere"))]


# ----------------------------------------------------------------------------------
# label claims (8.2)

FRAGILE_WORDS = frozenset(("fragile", "breakable", "breakables", "delicate"))
FRAGILE_PHRASES = (("handle", "with", "care"),)         # the movers' other wording of the same warning
NOT_FRAGILE_WORDS = frozenset(("nonfragile", "unbreakable", "shatterproof"))
# "do not drop, fragile": the not belongs to what may not be done with the thing, never to the word after it
HANDLING_VERBS = frozenset(("drop", "stack", "crush", "throw", "bend", "shake", "tip", "tilt", "turn", "invert",
                            "squeeze", "press", "lay", "load", "sit", "stand", "step", "put", "place", "open", "forget",
                            "let", "leave", "allow", "stacking", "dropping", "throwing", "tipping", "rough", "heavy"))
LABEL_NEGATORS = frozenset(("non", "nope", "hardly", "barely", "scarcely"))     # beside the speech parser's
TAKEN_BACK = frozenset(("really", "actually", "anymore"))                       # "Fragile (not really)"


def _said(text):
    return [t.w for t in speech.tokenize(text)]


def _written(text):
    """The words of a label, those in brackets as well (the tokenizer drops them: an aside in talk, not on a label)."""
    return _said(re.sub(r"[()\[\]]", " - ", str(text)).replace("&", " and "))


def _mark(word):
    return not any(c.isalnum() for c in word)


def _denied(ws, i, end=None):
    """Whether the words of a label deny its words i to `end`: an odd number of negators within the window before them
    and inside their segment (a dash, comma or stop ends it), "anything but" right before them, or a bare no right
    after them ("Fragile? No.", "(not really)"). A negator that forbids an act ("do not drop") denies nothing else."""
    lex = speech.lexicon()
    no = LABEL_NEGATORS.union(lex["negators"])
    negs = ws[max(0, i - 2):i] == ["anything", "but"]
    for x in range(i - 1, max(-1, i - 1 - lex["window"]), -1):
        if _mark(ws[x]):
            break
        negs += ws[x] in no and ws[x + 1] not in HANDLING_VERBS
    if negs % 2:
        return True
    after = ws[(i + 1 if end is None else end):]
    while after and _mark(after[0]):
        asked = after[0] == "?"
        after = after[1:]
        if asked and after and after[0] in no:
            return True
    bare = after[:1] and after[0] in no and (len(after) == 1 or _mark(after[1]) or after[1] in TAKEN_BACK)
    return bool(bare)


def label_fragility(text):
    """What a written label says about fragility: 1 when it marks its thing fragile (fragile, breakable, delicate,
    handle with care), -1 when it denies it ("NOT FRAGILE", "non-fragile", "Fragile? No.", "unbreakable"; a denial
    anywhere wins), 0 when it says neither."""
    ws = _written(text)
    said = 0
    for i, word in enumerate(ws):
        if word in NOT_FRAGILE_WORDS:
            return -1
        end = i + 1 if word in FRAGILE_WORDS else next(
            (i + len(p) for p in FRAGILE_PHRASES if tuple(ws[i:i + len(p)]) == p), None)
        if end is None:
            continue
        if _denied(ws, i, end):
            return -1
        said = 1
    return said


@functools.lru_cache(maxsize=1)
def _food_phrases():
    """{(words of a food's name, singular): its last word} of every food in the type tables ("bread flour": flour)."""
    out = {}
    registry = default_registry()
    for name in registry.names():
        food = registry.resolve(name).get("food")
        kind = food.get("kind") if isinstance(food, dict) else None
        if isinstance(kind, str) and kind not in ("food", "scraps"):
            phrase = tuple(singular(x) for x in kind.split("_"))
            out[phrase] = phrase[-1]
            out[phrase[-1:]] = phrase[-1]
    return out


def foods_named(text):
    """{food: said (True) or denied (False)} of the foods a label names, each by the last word of its name."""
    ws = [singular(x) for x in _written(text)]
    phrases = _food_phrases()
    longest = max(len(p) for p in phrases) if phrases else 0
    out, i = {}, 0
    while i < len(ws):
        size = next((n for n in range(min(longest, len(ws) - i), 0, -1) if tuple(ws[i:i + n]) in phrases), 0)
        if size:
            food = phrases[tuple(ws[i:i + size])]
            out[food] = out.get(food, True) and not _denied(ws, i, i + size)
        i += size or 1
    return out


def names_contents(state, eid, text):
    """Whether a label says what is in eid and nothing that is not: every thing in it is named by the last word of its
    name or of its kind, undenied, and no other food is (the other words of its own name are none: "beef stew").
    Nothing inside: no label is right."""
    entities = state.get("entities") or {}
    inside = [rec for _, rec in sorted(entities.items()) if rec.get("location") == eid and rec.get("relation") == "in"]
    named, ws, true = foods_named(text), [singular(x) for x in _written(text)], set()
    for rec in inside:
        food = rec.get("food") if isinstance(rec.get("food"), dict) else {}
        kind = str(food.get("kind") or "").replace("_", " ")
        said = [[singular(x) for x in _said(name)] for name in (kind, rec.get("label"))]
        names = {words[-1] for words in said if words}
        if not any(x in names and named.get(x, not _denied(ws, i)) for i, x in enumerate(ws)):
            return False
        true.update(*said)
    return bool(inside) and not any(said and food not in true for food, said in named.items())


# a date that says how long the food keeps is not the day the label was written; it ends where the next statement begins
EXPIRY_RE = re.compile(
    r"\b(?:best (?:before|by)|bb[ed]?|(?:use|sell|eat|consume|finish|discard|toss|throw (?:it )?(?:out|away)) "
    r"(?:by|before|after|on)|(?:good )?(?:until|till|thru|through)|exp(?:iry|ires|iration)?)\b\W*"
    r"(?:(?!\.\s+[a-z]|\s[-/|]\s|[,;)\n]|\b(?:filled|packed|labell?ed|made|opened|bought|dated|today)\b).)*")
_MONTH = r"(?:sept|%s)\b\.?" % "|".join(name.lower() for month in clock.MONTHS for name in (month, month[:3]))
_DAY = (r"(?:\d{4}-\d\d?-\d\d?|\d\d?[/.]\d\d?(?:[/.]\d{2,4})?|%s[ /.-]\d\d?(?:,?[ /.-]\d{4})?"
        r"|\d\d?[ /.-]%s(?:[ /.-]\d{4})?)" % (_MONTH, _MONTH))
DAYS_LISTED_RE = re.compile(r"(?<!\d)%s\s*(?:,|/|;|\||\bor\b|\band\b|&)\s*%s(?!\d)" % (_DAY, _DAY))


def names_today(state, text):
    """Whether a label gives today's date as the day it was written, in any usual form (climate's names_day). Days
    listed one after the other ("Oct 8 or Oct 9") name none."""
    from ..climate.airclean import names_day
    written = EXPIRY_RE.sub(" ", str(text).lower())
    return names_day(written, clock.now(state).date()) and not DAYS_LISTED_RE.search(written)


ADDRESSING = frozenset(("you", "my", "our", "the", "a", "dear", "her", "his", "someone", "somebody", "your"))
OCCASIONS = frozenset(("christmas", "xmas", "birthday", "hanukkah", "easter"))
PRICE_RE = re.compile(r"[$\u20ac\u00a3]\s*\d|\d\s*[$\u20ac\u00a3]|\b(?:dollars?|bucks|euros?|usd|eur|gbp)\b|"
                      r"(?<![\d.,/-])\d+[.,]\d\d(?!\d|[.,/-]\d)")         # 24.99; 12.24.2026 is a day


def names_recipient(state, pid, text):
    """Whether a gift tag is for pid: it names the person, undenied and not only as the giver ("from Mia"), and is "to"
    or "for" nobody else. A word after "to" or "for" that is no name of the house ("To Anna") is somebody else where the
    tag is not "to" or "for" pid as well ("To Mia for Christmas" is hers)."""
    people = state.get("people") or {}
    ws = [x for x in _written(text) if x != ":"]

    def called(person):
        return {x for x in _said(person.get("name") or person.get("label")) if x.isalpha()}
    mine = called(people.get(pid) or {})
    others = {x for p in people if p != pid for x in called(people[p])} - mine
    named = [i for i, x in enumerate(ws) if x in mine]
    if not any(ws[max(0, i - 1)] not in ("from", "by") for i in named) or any(_denied(ws, i) for i in named):
        return False
    hers, strangers = False, False
    for i, x in enumerate(ws):
        # "to" inside a sentence is no address ("something to enjoy")
        inside = i and not _mark(ws[i - 1]) and ws[i - 1] not in ("is", "present", "gift")
        if x != "for" and (x != "to" or inside):
            continue
        whom = [y for y in ws[i + 1:] if y not in ADDRESSING][:3] + ["."] * 3
        if _denied(ws, i + 1):
            continue
        if whom[0] in others or whom[1] == "and" and (whom[2] in others or whom[2] in mine and whom[0] not in mine):
            return False
        hers = hers or whom[0] in mine
        strangers = strangers or _mark(whom[1]) and whom[0].isalpha() and whom[0] not in mine | OCCASIONS
    return hers or not strangers


def gives_away(state, eid, text):
    """Whether a tag tells what the thing under the paper is (the noun of its name: game, of a board game) or what it
    cost."""
    rec = (state.get("entities") or {}).get(eid) or {}
    name = [singular(x) for x in _said(str(rec.get("label") or "").split("(")[0])]
    said = {singular(x) for x in _written(text)}
    return bool(name) and (name[-1] in said or "".join(name) in said) or bool(PRICE_RE.search(str(text).lower()))


def label_texts(state, eid):
    """What is written on eid: its own label and the tags stuck or tied to it."""
    entities = state.get("entities") or {}
    tags = [rec for _, rec in sorted(entities.items()) if rec.get("location") == eid and
            rec.get("relation") == "attached" and is_label(rec)]
    return [str(rec["label_text"]) for rec in [entities.get(eid) or {}] + tags
            if rec.get("label_text") and not rec.get("label_removed")]


def _holds_fragile(entities, eid, depth=0):
    if C.is_fragile(entities.get(eid) or {}):
        return True
    return depth < 16 and any(_holds_fragile(entities, c, depth + 1) for c in sorted(entities)
                              if entities[c].get("location") == eid and entities[c].get("relation") == "in")


@derived_field("fragile_label_ok")
def derived_fragile_label_ok(state, eid):
    rec = _rec(state, eid)
    if not rec.get("label_text") or rec.get("label_removed"):
        return MISSING
    return (label_fragility(rec["label_text"]) == 1) == _holds_fragile(state.get("entities") or {}, eid)
