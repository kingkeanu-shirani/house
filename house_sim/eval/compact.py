"""What an LLM agent is shown of an observation or a result message, within a limit (standard library only).

Nothing is ever cut as raw text: what does not fit is left out by structure, so the text stays valid JSON, every id in
it is whole, and a count stands where something is missing: "...(+3 more)" ends a list, "...": "+3 more" an object,
"...(+40 chars)" a text. Only what the agent itself was shown or wrote (the observation, its instruction, its note and
its own commands) decides what is kept; the same input always gives the same text.
"""
import json
import math
import re

BORING = {"soil": {"overall": "clean"}, "wetness": "looks dry", "temperature_c": "room temperature"}
OBS_DROP = ("instruction", "perception")
MIN_OBS_CHARS = 200     # a smaller limit gets the smallest valid summary: {"...":"+<number of channels> more"}
MAX_DEPTH = 32          # deeper nesting is counted, not shown (observations nest about 8 levels)
NEAR_CELLS = 4          # about the arms' reach in half-metre cells
FAR = 10 ** 6
NAMED_FIRST = 4         # so many things the instruction names outrank what is merely within reach
RECENT_FIRST = 8        # and so many just used or noted: a note may list more handles than there is room for
MARK = 24               # room for the longest marker, its key and a comma
RECORD = 60             # an object is worth showing from this size on (its label and one field more)
GONE = object()         # not even a count of the value fits

# channels in which a thing is named because something is happening to it
ALERT_CHANNELS = ("notices", "sounds", "mechanism_sounds", "smells", "air", "falling", "rolling", "messages",
                  "gestures", "request", "last_answer", "mechanism_notes")
DANGER_FIELDS = ("on_fire", "burning", "smoking", "leaking", "overflowing", "flooded", "spilled", "shattered",
                 "smashed", "sparking", "arcing", "flare_up", "alarm", "beeping", "chirping", "sounding", "in_motion")
DANGER_KINDS = ("fire",)    # a fire is an entity of its own, attached to what burns
MUNDANE_HAZARDS = ("floor_item", "lying")       # grid.hazards lists everything that stands or rests on the floor
# shares of the space when something must be shortened, and the order in which keys are dropped; every other key has 1
WEIGHTS = dict.fromkeys(ALERT_CHANNELS, 8)
WEIGHTS.update(people=20, visible_entities=12, holding=10, pets=10, room_id=8, hazards=8, label=6, occupant=5,
               leak=5, pos=5, location=5, kind=5, to=5, id=4, robot=3, connections=3, relation=2, posture=2, room=2,
               grid=2)
COMMON_WORDS = frozenset("""
    about after all am an and any are as at back be before by can check clean could did do does each for from get
    give go has have he her here him his home house how if in into is it its let make me my need new no not now of
    off ok on one onto or out over please put room set she should so some take that the their them then there
    these they thing this those to too under until up us use was we what when where which while who will with
    would you your
""".split())

# where a text may end: at a space, quote or bracket, a comma outside a number, or Chinese and Japanese punctuation
# (no spaces there); not at a colon or slash, which stand inside ids ("q:which:drawer")
ENDS = re.compile(r'[\s;|"()\[\]{}\u3001\u3002\uff01\uff08\uff09\uff0c\uff1a\uff1b\uff1f]|(?<!\d),|,(?!\d)')

OMITTED = "{} {} entities by name only (also_visible); go to or inspect one to read more"
SHORTENED = "+N more = left out; inspect, move closer, look or recall may show it"
NARROW = " (+N more = left out; a narrower command may show it)"


def dumps(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _size(value):
    return len(dumps(value))


def _more(n):
    return "...(+{} more)".format(n)


def _dict(value):
    return value if isinstance(value, dict) else {}


def empty(v):
    return v is None or v == "" or v == [] or v == {}


def _prune(value, max_list=None, drop=True, depth=0):
    """A copy with lists capped at max_list, without empty fields and with floats rounded (drop); non-finite floats
    become words ("nan", "inf": JSON has no such numbers) and nesting below MAX_DEPTH a count."""
    if isinstance(value, dict):
        if value and depth >= MAX_DEPTH:
            return {"...": "+{} more".format(len(value))}
        out = {}
        for k, v in value.items():
            pv = _prune(v, max_list, drop, depth + 1)
            if not (drop and empty(pv)):
                out[k] = pv
        return out
    if isinstance(value, (list, tuple)):
        if value and depth >= MAX_DEPTH:
            return [_more(len(value))]
        items = [_prune(v, max_list, drop, depth + 1) for v in value[:max_list]]
        return items + [_more(len(value) - len(items))] if len(value) > len(items) else items
    if isinstance(value, float):
        return str(value) if not math.isfinite(value) else round(value, 3) if drop else value
    return value


def cut_text(text, limit, size=len, mark="...(+{} chars)"):
    """text within limit (measured by size), cut between words so that no id or number is halved, with how much is
    missing; "" when not even the mark fits."""
    if size(text) <= limit:
        return text
    keep = min(len(text), max(0, limit))
    ends = [m.start() for m in ENDS.finditer(text, 0, keep + 1)]
    while ends:
        end = ends.pop()
        if end >= keep:
            continue
        head = text[:end].rstrip()
        if not head:
            break
        short = head + mark.format(len(text) - len(head))
        over = size(short) - limit
        if over <= 0:
            return short
        keep = end - over + 1       # a character less is at least one less in size
    short = mark.format(len(text))
    return short if size(short) <= limit else ""


# ----- shortening by structure --------------------------------------------------------------------------------------
def _fit(value, limit, max_list=None):
    """value, shortened until its JSON text has at most limit characters; GONE when not even a count fits."""
    whole = _prune(value, max_list, drop=False)
    if _size(whole) <= limit:
        return whole
    if isinstance(value, str):
        return cut_text(value, limit, _size) or GONE
    if limit < MARK + 2:
        return GONE
    if isinstance(value, list):
        return [v for _, v in _front([(None, v) for v in value], limit, max_list)] or GONE
    if isinstance(value, dict):
        return _fit_dict(value, limit, max_list)
    return GONE


def _front(items, limit, max_list):
    """The leading (key, value) items that fit, then a marker item. An item is shortened only when it alone would take
    more than a quarter of the limit."""
    room, cap, out = limit - 2 - MARK, max(limit // 4, 3 * RECORD), []
    for key, value in items[:max_list]:
        free = room - 1 - (0 if key is None else _size(key) + 1)
        short = _fit(value, min(cap, free), max_list) if free >= cap or not out else _prune(value, max_list, drop=False)
        if short is GONE or _size(short) > free:
            break
        out.append((key, short))
        room = free - _size(short)
    left = len(items) - len(out)
    if left:
        out.append((None, _more(left)) if items[0][0] is None else ("...", "+{} more".format(left)))
    return out


def _fit_dict(value, limit, max_list=None):
    """The heaviest keys (WEIGHTS) that have room for at least a count, the small values whole and the big ones sharing
    what is left by weight, then how many keys are missing."""
    room, floor, kept, cost = limit - 2 - MARK, 0, [], {}
    for key in sorted(value, key=lambda k: -WEIGHTS.get(k, 1)):
        name = _size(str(key)) + 2          # the key, its colon and a comma
        cost[key] = name + _size(_prune(value[key], max_list, drop=False))
        least = min(cost[key], name + (RECORD if isinstance(value[key], dict) and key not in WEIGHTS else MARK))
        if floor + least <= room:
            floor += least
            kept.append(key)
    left, out = sum(WEIGHTS.get(k, 1) for k in kept), {}
    for key in sorted(kept, key=lambda k: cost[k] / WEIGHTS.get(k, 1)):
        share = room * WEIGHTS.get(key, 1) // left - _size(str(key)) - 2
        left -= WEIGHTS.get(key, 1)
        if key == "visible_entities" and isinstance(value[key], dict) and cost[key] > share:
            short = dict(_front(list(value[key].items()), share, max_list)) if share >= MARK + 2 else GONE
        else:
            short = _fit(value[key], share, max_list)
        if short is not GONE:
            out[key] = short
            room -= _size(str(key)) + 2 + _size(short)
    shown = {k: out[k] for k in kept if k in out}
    if len(shown) < len(value):
        shown["..."] = "+{} more".format(len(value) - len(shown))
    return shown


# ----- what matters ---------------------------------------------------------------------------------------------------
def _ids(text):
    """The words and ids of a text and the place of their last mention. The text may be JSON: the n of an escaped line
    break is no part of the id after it."""
    return {word: place for place, word in enumerate(re.findall(r"[\w-]+", re.sub(r"\\[bfnrt]", " ", text)))}


def _words(text):
    """The telling words of a text, lower case."""
    return {w for w in re.findall(r"[^\W\d_]{2,}", str(text or "").lower()) if w not in COMMON_WORDS}


def _forms(words):
    """The words, and those in -s and -es without the ending too: "mugs" and "mug" share a form."""
    return words | {w[:-1] for w in words if w.endswith("s")} | {w[:-2] for w in words if w.endswith("es")}


def _likeness(record, named, here):
    """How well the named words fit a thing: 3 its whole label, 2 its whole kind, 1 a word of either, 0 not at all.
    The words of the room itself (here) say nothing about a thing in it."""
    found = []
    for key in ("label", "kind"):
        words = _words(record.get(key)) - here
        hits = sum(1 for w in words if _forms({w}) & named)
        found.append((hits, hits > 0 and hits == len(words)))
    return 3 if found[0][1] else 2 if found[1][1] else 1 if found[0][0] or found[1][0] else 0


def _distance(record, entities, robot_pos):
    """Cells from the robot to a thing or to what holds it, however many things are in between; -1 what the robot holds, 0
    what is in or on that, far when its place is not known."""
    pos = record.get("pos")
    for depth in range(MAX_DEPTH):
        if record.get("location") == "robot":
            return 0 if depth else -1
        if pos:
            break
        record = _dict(entities.get(record.get("location")))
        pos = record.get("pos")
    if not pos or len(pos) < 2:
        return FAR
    try:
        cells = abs(float(pos[0]) - float(robot_pos[0])) + abs(float(pos[1]) - float(robot_pos[1]))
    except (TypeError, ValueError, LookupError, OverflowError):
        return FAR
    return cells if math.isfinite(cells) else FAR


def _name(record):
    return str(_dict(record).get("label") or _dict(record).get("kind") or "thing")


def _ranked(obs, entities, instruction, recent):
    """The handles in the order they are kept, and nearest first. Kept, nearest first in each group: held things and
    dangers; the few things last mentioned in recent (just used or noted) and those the instruction names best; what is
    within reach; what else is noted or shares a word with the instruction; the rest."""
    robot_pos = _dict(obs.get("robot")).get("pos") or [0, 0]
    alerts = set(_ids(dumps([_prune(obs.get(k)) for k in ALERT_CHANNELS])))
    alerts.update(str(h.get("source")) for h in _dict(obs.get("grid")).get("hazards") or ()
                  if isinstance(h, dict) and h.get("kind") not in MUNDANE_HAZARDS)
    held, said = set(obs.get("holding") or ()), _ids(str(recent or ""))
    last = {h: max(said.get(h, -1), said.get(h.replace("obj_", "", 1), -1)) for h in entities}  # a note may drop obj_
    used = sorted((h for h in entities if last[h] >= 0), key=lambda h: (-last[h], h))
    here = _words(obs.get("room_id"))
    named = _forms(_words(instruction) - here)
    like = {h: _likeness(_dict(r), named, here) for h, r in entities.items()}
    far = {h: _distance(_dict(r), entities, robot_pos) for h, r in entities.items()}
    asked = set(sorted((h for h in entities if like[h] > 1), key=lambda h: (-like[h], far[h], h))[:NAMED_FIRST])

    def group(handle):
        fields = _dict(entities[handle])
        if (far[handle] < 0 or handle in held or handle in alerts or fields.get("kind") in DANGER_KINDS
                or any(fields.get(f) for f in DANGER_FIELDS)):
            return 0
        if handle in asked or handle in used[:RECENT_FIRST]:
            return 1
        if far[handle] <= NEAR_CELLS or fields.get("location") in held:
            return 2
        return 3 if like[handle] or handle in used else 4

    nearest = sorted(entities, key=lambda h: (far[h], h))
    return sorted(nearest, key=group), nearest


# ----- the two texts an agent reads -----------------------------------------------------------------------------------
def compact_observation(obs, max_list=25, max_entities=80, max_chars=16000, instruction="", recent=""):
    """The observation as compact JSON text of at most max_chars characters, every handle verbatim.

    Empty fields and unremarkable defaults are dropped and lists capped. When there is no room for every entity's record,
    those that matter keep theirs (_ranked: instruction is the agent's own, recent its note and last commands), fewer and
    fewer down to five until the text fits, and the rest are named in also_visible (handle: label; at most a quarter of
    the text): what the robot sees, the agent is told. If it still does not, every channel is shortened by structure (_fit_dict). Below MIN_OBS_CHARS only the
    number of channels is given."""
    obs = {k: v for k, v in (obs or {}).items() if k not in OBS_DROP}
    if obs.get("weather_now") == obs.get("weather"):
        obs.pop("weather_now", None)
    cleaned = {handle: {k: v for k, v in record.items() if BORING.get(k, GONE) != v}
               if isinstance(record, dict) else record for handle, record in _dict(obs.get("visible_entities")).items()}
    ranked, nearest = _ranked(obs, cleaned, instruction, recent)
    most = limit = max(1, int(max_entities))
    while True:
        keep = set(ranked[:limit])
        trimmed = dict(obs)
        trimmed["visible_entities"] = {h: cleaned[h] for h in cleaned if h in keep}
        omitted = len(cleaned) - len(keep)
        if omitted > 0:
            trimmed["visible_entities_omitted"] = OMITTED.format(
                omitted, "farther" if keep == set(nearest[:limit]) else "other")
            names = [(h, _name(cleaned[h])) for h in ranked if h not in keep]
            trimmed["also_visible"] = dict(_front(names, max_chars // 4, None))
        text = dumps(_prune(trimmed, max_list))
        if len(text) <= max_chars:
            return text
        if limit <= 5:
            break
        limit = max(5, int(limit * 0.7))
    everything = _prune(dict(obs, visible_entities={h: cleaned[h] for h in ranked[:most]}))
    if max_chars < MIN_OBS_CHARS:
        return dumps({"...": "+{} more".format(len(everything))})
    note = {"shortened": SHORTENED}
    note.update(_fit_dict(everything, max_chars - _size(note) - (MARK if len(ranked) > most else 0), max_list))
    if len(ranked) > most and "visible_entities" in note:       # those beyond max_entities count too
        shown = {h: r for h, r in note["visible_entities"].items() if h != "..."}
        note["visible_entities"] = dict(shown, **{"...": "+{} more".format(len(ranked) - len(shown))})
    return dumps(note)


def compact_message(message, limit):
    """A result message on one line within limit: a JSON answer shortened by structure, any other text between words."""
    text = re.sub(r"\s+", " ", str(message if message is not None else "")).strip()
    if len(text) <= limit:
        return text
    try:
        value = json.loads(str(message))
    except (ValueError, RecursionError):
        value = None
    if isinstance(value, (dict, list)):
        value = _prune(value, drop=False)
        if _size(value) <= limit:       # only the spaces had to go
            return dumps(value)
        short = _fit(value, limit - len(NARROW))
        if short is not GONE:
            return dumps(short) + NARROW
    return cut_text(text, limit)
