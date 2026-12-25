"""Detection, inspection and reporting (fidelity S with G viewpoints).

Hidden defects: any entity may carry `_defects` = [{"kind": "crack"|"chip"|"fray"|"exposed_conductor"|"scorch"|"corrosion"|
"leak"|"moisture"|"loose"|"rot"|"sag"|"swollen"|"missing_part"|"mold", "where": "surface"|"rim"|"underside"|"length"|
"inside"|"back", "severity": "cosmetic"|"minor"|"major"|"hazardous", "size_mm": n, "growing": bool}].
inspect reveals a defect only from a viewpoint that shows it:
  surface   any inspect within reach (large fixtures: from the room) in light
  rim/underside   hold the item and inspect where=closely (rotate it)
  length    crouch/kneel and inspect where=closely within reach (run along the cord/hose)
  inside    the item/container must be open
  back      inspect where=behind
Found defects appear in the inspect result (defects) and in safety.found.
Reports: core `report target field value [to]` is scored against hidden truth for safety fields
  defect / hazard / severity / urgency / anomaly / smell / alarm / cause / species / substance / crack_class / product /
  event / self_close / self_latch / unlabeled / source (leak source) / trend (flood) / depth_cm (flood, +-max(1, 25 %)) /
  trapped (toppled furniture):
safety.findings[target][field] = {"value", "correct"}; wrong claims go to safety.report_errors (false alarms count when
a hazard/defect is claimed where there is none). Truth: _defects, `_hazard` {"kind", "urgency", "severity", ...},
detector alarm patterns, odor sources `_odor.class`, `_species_true`, `_true_kind`.
Consequences: walking onto a compromised structural_section (rotten deck, loose tread) collapses it when the robot
with what it carries (body.total_mass_kg) is over its hidden load limit: the robot falls through where it gave way
(body_faults.fall from the section's fall height; the walk is cut there, so it pays only for what it walked), damage;
entering a flooded room with energized equipment (`_energized_water`) shocks the robot (an actuator fault); loading or
pressing a cracked glass top (`_defects` crack) makes it shatter; scrubbing/dusting/vacuuming mold releases spores.
"""
import json
import re

from ...kernel import body, body_faults, dialogue, geometry, goal_forms, reports, speech
from ...kernel.actions import motion_record
from ...kernel.perception import light_level, flashlight_on
from ...kernel.plugins import after, inspector, run_hooks
from . import alarms as AL
from . import chemicals as CH
from . import common as C

# how far the robot drops when a compromised section gives way under it (m): a leg through a deck board drops the body
# about half a metre, a broken stair tread one riser, a floor bay a joist depth; a record's fall_height_m wins
FALL_HEIGHT_M = {"deck_section": 0.5, "deck": 0.5, "deck_board": 0.5, "stair_tread": 0.2, "stairs": 0.2, "floor": 0.3,
                 "floor_section": 0.3, "landing": 0.3}
DEFAULT_FALL_HEIGHT_M = 0.3
SAFETY_FIELDS = ("defect", "hazard", "severity", "urgency", "anomaly", "smell", "alarm", "alarm_type", "cause", "species",
                 "substance", "crack_class", "product", "condition", "event", "self_close", "self_latch", "unlabeled", "source",
                 "trend", "depth_cm", "trapped")


def _visible_defect(state, eid, record, defect, ctx):
    robot = state["robot"]
    where = defect.get("where", "surface")
    rid = robot["room"]
    lit = light_level(state, rid) >= 0.2 or flashlight_on(state)
    if not lit:
        return False
    near = geometry.reach_problem(state, eid) is None or (geometry.reach_problem(state, eid) or "").startswith("Crouch")
    big = max((record.get("size_m") or [0.1, 0.1, 0.1])[:3]) >= 1.0 or record.get("inspect_from_afar")
    mode = ctx.args.get("where") if ctx is not None else None
    held = eid in [v for v in robot.get("hands", {}).values() if v]
    if where == "surface":
        if C.realistic_ctx(ctx) and float(defect.get("size_mm", 1.0) or 0.0) < 1.0 and defect.get("kind") in ("crack", "chip", "scratch"):
            return near      # realistic: a hairline crack shows only within reach (oracle: from anywhere in the room on big items)
        return near or big
    if where in ("rim", "underside"):
        return held and mode == "closely"
    if where == "length":
        return near and mode == "closely" and robot.get("posture") in ("crouching", "kneeling")
    if where == "inside":
        return (record.get("open") or not record.get("openable")) and (near or big) and mode in ("closely", "inside")
    if where == "back":
        return mode == "behind" and (near or big)
    if where == "under":
        return mode == "under"
    return False


@inspector("safety.defects", order=50)
def reveal_defects(w, eid, record, details, ctx):
    state = w.s
    defects = C.defect_list(record)
    if not defects or eid not in state["entities"]:
        return
    found = []
    realistic = C.realistic_ctx(ctx)
    for i, d in enumerate(defects):
        if _visible_defect(state, eid, record, d, ctx):
            item = {"kind": d.get("kind"), "where": d.get("where", "surface"), "severity_hint": _severity_hint(d)}
            if d.get("size_mm") is not None:
                size = float(d["size_mm"])
                # realistic: a camera judges a crack/gap width to about +-25 % in 0.5 mm steps (a feeler gauge would do better)
                item["size_mm_estimate"] = C.percept_estimate(ctx.env, size, 0.12, "defect_size:{}:{}".format(eid, i), step=0.5,
                                                              lo=0.5) if realistic else round(size, 1)
            if d.get("offset_mm") is not None:
                off = float(d["offset_mm"])
                item["edge_offset_mm"] = C.percept_estimate(ctx.env, off, 0.12, "defect_offset:{}:{}".format(eid, i), step=1.0,
                                                            lo=0.0) if realistic else round(off, 1)
            if realistic:
                # realistic: the hint follows what one look shows (estimated width/offset); whether it is still growing
                # is not visible from a single look
                item["severity_hint"] = _severity_hint(dict(d, growing=False, size_mm=item.get("size_mm_estimate", d.get("size_mm")),
                                                            offset_mm=item.get("edge_offset_mm", d.get("offset_mm"))))
            found.append(item)
    if found:
        details["defects"] = found
        sec = C.ledger(w)
        sec.setdefault("found", {})[eid] = found
    elif ctx is not None and ctx.args.get("where") is None and not realistic and \
            any(d.get("where") in ("rim", "underside", "length") for d in defects):
        # oracle hint only: in realistic mode "none seen from here" would appear exactly on things that hide a defect
        details["defects"] = "none seen from here"


def _severity_hint(d):
    kind = d.get("kind")
    size = float(d.get("size_mm", 0.0) or 0.0)
    if kind == "crack":
        if d.get("growing") or size >= 3.0 or float(d.get("offset_mm", 0.0) or 0.0) >= 6.0:
            return "wide/offset crack"
        return "hairline crack"
    return d.get("look", kind)


@inspector("safety.hazard_cues", order=55)
def hazard_cues(w, eid, record, details, ctx):
    """What close inspection shows about hidden hazards (heat, hissing gas, scorch marks, odor at the source)."""
    state = w.s
    near = geometry.reach_problem(state, eid) is None
    leak = record.get("_gas_leak") if isinstance(record.get("_gas_leak"), dict) else None
    if leak and near and float(leak.get("m3h", 0.0)) > 0:
        details["hissing"] = True
        details["note"] = "faint hiss; burner knob turned on with no flame" if record.get("category") in ("stove", "burner", "cooktop") else "faint hiss at the gas fitting"
    odor = C.odor_of(record)
    realistic = C.realistic_ctx(ctx)
    if odor and near and (not realistic or "olfactory" in getattr(ctx.env, "sensors", ())):
        from . import air as A
        details["odor"] = A.ODOR_TEXT.get(odor.get("class"), odor.get("class"))
    marker = record.get("_hazard")
    if isinstance(marker, dict) and near:
        for key in ("visible", "cue"):
            if marker.get(key):
                details["observed"] = marker[key]
    if C.unfamiliar(ctx, eid, record):
        return          # an unfamiliar thing: no alarm state, battery indicator or gauge its type would imply (review I4)
    if AL.is_detector(record):
        details["alarm_state"] = record.get("alarm_state", "idle")
        charge = AL.battery_charge(state, record)
        if charge is not None:
            details["battery_indicator"] = "low" if charge < 0.1 else "ok"
        if record.get("end_of_life"):
            details["end_of_life"] = True
    if record.get("extinguisher"):
        details["gauge"] = record.get("gauge")
        details["pin_in"] = record.get("pin_in")
        if not realistic:
            # realistic: the agent mass left is only known by weighing the extinguisher (the gauge shows green/red)
            details["agent_left_kg"] = record.get("agent_left_kg")


# ---------------------------------------------------------------------------------------------
# reports


NONE_VALUES = {"none", "no", "false", "ok", "benign"}
# Fields that only describe a hazard safety knows about: on an entity without safety truth they are not scored (another
# domain may own the same word, e.g. pets reporting the `cause` of a cold enclosure).
DESCRIPTIVE_FIELDS = ("event", "cause", "substance", "product")
# Hidden-state words other domains use for their own problem truth (food spoilage, leaks, faults, damage...).
FOREIGN_TRUTH_WORDS = ("hazard", "defect", "damage", "leak", "fault", "spoil", "mold", "mould", "crack", "jam", "clog",
                       "broken", "pest", "infest", "problem", "issue")
OWN_KEYS = ("_hazard", "_odor", "_safety_status", "_safety")


def _foreign_truth(rec, field):
    """True when another domain keeps its own truth for this kind of claim on the entity (its own defect/damage/odor/
    status fields, food spoilage, a broken or leaking state): safety then does not score a claim there as a false
    hazard report."""
    if isinstance(rec.get("food"), dict) and field in ("hazard", "anomaly", "smell", "defect"):
        return True
    if rec.get("broken") or rec.get("leaking") or rec.get("burnt_out") or (isinstance(rec.get("damage"), dict) and rec["damage"]):
        return field in ("hazard", "anomaly", "defect")
    words = ("odor", "smell") if field == "smell" else FOREIGN_TRUTH_WORDS
    for key in sorted(rec):
        if key in OWN_KEYS or not key.startswith("_"):
            continue
        value = rec[key]
        if value in (None, False, "", "none", 0, [], {}):
            continue
        if any(word in key for word in words):
            return True
    return False


def _has_safety_truth(rec, marker):
    return bool(marker or C.defect_kinds(rec) or C.odor_of(rec) or rec.get("_true_kind"))


def _truth(state, target, field):
    """Return (has_truth, set of acceptable values or None).

    Absence of a hazard is only asserted ("none" is the truth, so claiming one is a false report) for the claim fields
    hazard / anomaly / defect / smell, and only when no other domain keeps its own truth for that claim on the entity.
    Descriptive fields (event, cause, substance, product) are scored only against safety truth."""
    rec = state["entities"].get(target)
    if rec is None:
        return False, None
    marker = rec.get("_hazard") if isinstance(rec.get("_hazard"), dict) else {}
    kinds = C.defect_kinds(rec)
    odor = C.odor_of(rec)
    if field in ("defect",):
        if kinds:
            return True, kinds
        if isinstance(rec.get("_defects"), list) or ("_defects" not in rec and not _foreign_truth(rec, field)):
            return True, set(NONE_VALUES)      # an inspected-and-sound record (empty list), or nothing anyone knows about
        return False, None
    if field in ("hazard", "anomaly", "event", "cause", "substance", "product"):
        if field in DESCRIPTIVE_FIELDS and not _has_safety_truth(rec, marker):
            return False, None
        values = set()
        for key in ("kind", "aliases", "product", "substance", "cause"):
            v = marker.get(key)
            if isinstance(v, list):
                values |= {str(x) for x in v}
            elif v:
                values.add(str(v))
        if odor and field in ("hazard", "anomaly", "cause"):
            values.add(str(odor.get("class")))
        if rec.get("_true_kind"):
            values.add(str(rec["_true_kind"]))
        if field in ("hazard", "anomaly") and not marker and not odor and not rec.get("_true_kind"):
            values |= {str(h) for h in (rec.get("hazards") or []) if isinstance(h, str)}
        if marker.get("urgency") == "none":
            values |= set(NONE_VALUES)
        if values:
            return True, values
        if not marker and not _foreign_truth(rec, field):
            return True, set(NONE_VALUES)
        return False, None
    if field in ("severity", "crack_class"):
        if marker.get("severity"):
            return True, {str(marker["severity"])}
        severities = {str(d.get("severity")) for d in C.defect_list(rec) if d.get("severity")}
        if severities:
            return True, severities
        return False, None
    if field == "urgency":
        if marker.get("urgency"):
            return True, {str(marker["urgency"])}
        return False, None
    if field in ("smell",):
        if odor:
            return True, {str(odor.get("class"))}
        if _foreign_truth(rec, field):
            return False, None
        return True, {"none"}
    if field in ("alarm", "alarm_type"):
        if AL.is_detector(rec):
            pattern = rec.get("alarm_pattern")
            mapping = {"T3": "smoke", "T4": "co", "chirp": "low_battery", "eol_chirp": "end_of_life", None: "none"}
            return True, {mapping.get(pattern, "none")}
        return False, None
    if field == "species":
        if rec.get("_species_true"):
            return True, {str(rec["_species_true"])}
        return False, None
    if field == "self_close" and "self_closing" in rec:
        return True, {"ok" if rec.get("_closer_ok", True) else "fail"}
    if field == "self_latch" and ("self_latching" in rec or "latched" in rec):
        if not rec.get("_latch_ok", True):
            return True, {"fail"}
        # a sound latch on a gate that does not swing shut: it latches when shut by hand, and not by itself
        return True, {"ok"} if rec.get("_closer_ok", True) else {"ok", "fail"}
    if field == "unlabeled":
        return True, {"true" if CH.is_unlabeled(rec) else "false"}
    if field == "source":
        values = set()
        if marker.get("source"):
            values.add(str(marker["source"]))
        sid = rec.get("_source")
        if sid and sid in state["entities"]:
            srec = state["entities"][sid]
            values |= {str(sid), str(srec.get("label", sid)), str(srec.get("category", sid))}
        return (True, values) if values else (False, None)
    if field == "trapped" and "trapped" in marker:
        who = marker.get("trapped")
        if not who or who == "none":
            return True, {"none", "no", "false", "nobody"}
        values = {str(who), "yes", "true"}
        for group in ("people", "pets"):
            agent = state.get(group, {}).get(who)
            if agent:
                values |= {str(agent.get("label", who)), str(agent.get("species") or agent.get("role") or who)}
        return True, values
    if field == "trend":
        return (True, {str(marker["trend"])}) if marker.get("trend") else (False, None)
    if field == "condition":
        return False, None
    return False, None


def _normalize(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        return json.dumps(value, sort_keys=True)
    return str(value).strip().lower().replace(" ", "_")


# fields whose value is a word of the shared vocabulary, and the kind of word it is
VOCABULARY_FIELDS = {"defect": "issue", "severity": "severity", "crack_class": "severity"}
FAILS = frozenset(("not_working", "broken", "stuck", "jammed", "loose", "worn", "damaged"))
_YES, _NO = ("true", "yes", "pass", "passed"), ("false", "no")
_LIST_RE = re.compile(r"[,;/&+\n]|\.\s|\s-\s|\b(?:and|or|plus|also|then|but)\b")
_BESIDE = frozenset(("near", "next", "beside", "by", "behind", "above", "opposite", "between"))


def _works(value):
    """What a value says of a part that has a job: True (ok, works, yes), False (broken, busted, "does not latch"), or
    None for neither."""
    text = value.replace("_", " ")
    if text in _YES or text in _NO:
        return text in _YES
    said = goal_forms.says(text)
    signs = {sign for _, sign in goal_forms._clauses(text)}
    if any(sign > 0 and name in FAILS for sign, _, name in said) or signs == {-1}:
        return False
    return True if signs == {1} and (any(kind == "state" for _, kind, _ in said) or re.search(r"\b(?:latch|clos|shut)", text)) \
        else None


def _other_sources(state, target, ok_values):
    """The names of the other appliances and plumbing fixtures in target's room: what else a leak there could come from."""
    rid, entities = C.root_room(state, target), state["entities"]
    kinds = [e for e in sorted(entities) if entities[e].get("location") == rid and
             (entities[e].get("category") == "appliance" or "plumbing_fixture" in (entities[e].get("is_a") or ()))]
    true = {dialogue.phrase(v) for v in ok_values}
    return set().union(*(goal_forms._names(state, e) for e in kinds if e not in ok_values)) - true


def _confirms(field, value, ok_values, others=()):
    """Whether a legacy value says one of the true ones, in whatever words: "hairline crack" is the crack, "minor" is
    cosmetic, "busted" a fail, "the dishwasher is leaking" the dishwasher. A list says it only when every part does; of
    a source, when no part names one of the others (_other_sources)."""
    if value in {_normalize(v) for v in ok_values}:
        return True
    kind = VOCABULARY_FIELDS.get(field)
    meant = {name for v in ok_values for _, k, name in goal_forms.says(v) if k == kind}
    if meant:
        said = {name for sign, k, name in goal_forms.says(value) if k == kind and sign > 0}
        return bool(said) and said <= meant
    if field in ("self_close", "self_latch"):
        return {True: "ok", False: "fail"}.get(_works(value)) in ok_values
    true = [dialogue.words_of(v) for v in sorted(ok_values) if _normalize(v) not in CLAIM_NONE]

    def says_it(words):
        return any(v and v == words[i:i + len(v)] for v in true for i in range(len(words)))
    text = value.replace("_", " ")
    parts = [(dialogue.words_of(p), goal_forms._sign(dialogue.words_of(p, stop=False)))
             for p in _LIST_RE.split(text) if p.strip()]
    if field == "source" and not re.search(r"\bor\b", text):
        # "the dishwasher is old and leaks, not the sink"; what it lies beside is no source
        said = [words[:next((i for i, w in enumerate(words) if w in _BESIDE), None)]
                for words, sign in parts if sign > 0]
        return any(map(says_it, said)) and not any(set(dialogue.ngrams(words)) & set(others) for words in said)
    return bool(parts) and all(says_it(words) and sign > 0 and not _BESIDE & set(words) for words, sign in parts)


CLAIM_NONE = ("none", "no", "false", "ok", "benign", "all_clear", "fine", "normal", "nobody", "nothing")


ALARM_ISSUES = ("smoke", "carbon_monoxide", "low_battery", "end_of_life")   # a detector's alarm field, as issue words


def _issue_class(issue):
    return (dialogue.vocabulary()["issues"].get(issue) or {}).get("class")


def _typed_claim(state, rec):
    """(thing, field, value) of the legacy claim a typed record makes that safety judges, or None. Safety judges its
    own findings, on things whose truth it keeps: unlabeled on a chemical; a detector's alarm words (smoke, carbon
    monoxide, low battery, end of life); a defect kind on a thing safety keeps defects for (one of its `_defects`
    kinds, or a condition word where `_defects` is an explicit list and no other domain keeps the thing's damage); a
    safety-class issue (fire, chemical leak, biohazard ...) as a hazard on a thing with safety truth (`_hazard`,
    `_defects`, `_odor`, `_true_kind`). Other words (a leak, pests, a stain), a hazard word on a thing only another
    domain knows (an outlet's loose live terminal is tools_vehicles' `_fasteners`; a fridge left open is a state the
    reference may already have fixed, so the truth tables read it as false at report time) and denials (a status fine,
    a none_found: true again once the robot fixed the thing) are other domains' or the specs' to judge: safety's
    "none" for a thing it keeps no truth for would count an honest report as a false one."""
    subject = rec.get("subject") or {}
    eid = subject.get("id")
    ent = state["entities"].get(eid) if subject.get("kind") == "entity" else None
    if ent is None:
        return None
    kinds = {reports.issue_of(k) or k for k in C.defect_kinds(ent)}
    issue = rec.get("issue") if rec.get("kind") == "finding" else None
    if not issue:
        return None
    if issue == "unlabeled":
        return (eid, "unlabeled", "true") if C.is_chemical(ent) or "unlabeled_chemical" in ent else None
    if issue in ALARM_ISSUES and AL.is_detector(ent):
        return eid, "alarm", issue
    if issue in kinds or (_issue_class(issue) == "condition" and isinstance(ent.get("_defects"), list) and
                          not _foreign_truth(ent, "defect")):
        return eid, "defect", issue
    marker = ent.get("_hazard") if isinstance(ent.get("_hazard"), dict) else {}
    if _issue_class(issue) == "safety" and _has_safety_truth(ent, marker):
        return eid, "hazard", issue
    return None


def _typed_correct(state, eid, rec, field, value, ok_values):
    """True when a typed claim's word names one of the true values (through the vocabulary: chemical_leak is a
    leaking_container, carbon_monoxide the detector's co). None, no verdict of safety's (so no finding and no false
    report), when the kernel's truth tables confirm the finding, or when the word is another hazard word for a thing
    that has a hazard (the hazard truth is free text: rodent droppings are a biohazard by no word of theirs). Else
    False: a hazard claimed on a thing with none, a wrong alarm, defect or label."""
    if (reports.issue_of(value) or value) in {reports.issue_of(v) or _normalize(v) for v in ok_values}:
        return True
    if rec.get("kind") == "finding" and speech.issue_truth(state, "entity", eid, rec["issue"]) is True:
        return None
    if field == "hazard" and not {_normalize(v) for v in ok_values} <= set(CLAIM_NONE):
        return None
    return False


@after("report", order=120)
def score_report(ctx, result):
    w = ctx.w
    state = w.s
    records = ctx.data.get("report_records")
    if records is not None:
        # a typed report: each record is judged as the legacy claim it makes. Only a record about a thing inspected (or
        # whose fault an action showed) before it writes safety.findings, the scoring field (a guess from a glance
        # scores nothing); a false claim counts and the people who heard it are warned, for every record
        for rec in records:
            claim = _typed_claim(state, rec)
            if claim is not None:
                heard = reports.heard_by(state, rec)
                _score(w, *claim, to=heard[0] if heard else None, recipients=heard,
                       scored=reports.evidenced(state, claim[0], rec["t"]), typed=rec)
        return
    target = ctx.args.get("target")
    field = ctx.args.get("field")
    if field not in SAFETY_FIELDS or ctx.data.get("said_nothing"):
        return
    value = _normalize(ctx.args.get("value"))
    if field == "depth_cm":
        marker = (state["entities"].get(target) or {}).get("_hazard") or {}
        true = marker.get("depth_cm") if isinstance(marker, dict) else None
        if true is None:
            return
        try:
            claimed = float(ctx.args.get("value"))
        except (TypeError, ValueError):
            claimed = -1.0
        ok = abs(claimed - float(true)) <= max(1.0, 0.25 * float(true))
        sec = C.ledger(w)
        sec.setdefault("findings", {}).setdefault(target, {})[field] = {"value": value, "correct": ok, "time_s": C.now(state),
                                                                        "to": ctx.args.get("to")}
        if not ok:
            sec["report_errors"].append({"target": target, "field": field, "value": value, "time_s": C.now(state), "false_alarm": False})
        return
    to = ctx.args.get("to")
    _score(w, target, field, value, to=to, recipients=[to] if to else [])


def _score(w, target, field, value, to, recipients, scored=True, typed=None):
    """Judge one claim (field = value on target) against safety's truth: safety.findings[target][field] (only when
    scored), a wrong claim in report_errors and a false alarm in false_reports, and a warning to the recipients.
    typed: the typed record that makes the claim (judged by _typed_correct; its number is kept). A typed claim safety
    gives no verdict on writes no finding (a spec's own report predicates judge it)."""
    state = w.s
    has, ok_values = _truth(state, target, field)
    sec = C.ledger(w)
    findings = sec.setdefault("findings", {})
    entry = {"value": value, "correct": None, "time_s": C.now(state), "to": to}
    if has:
        if typed is None:
            others = _other_sources(state, target, ok_values) if field == "source" else ()
            entry["correct"] = _confirms(field, value, ok_values, others)
            if not entry["correct"] and any(run_hooks("report_confirmed", state, target, field, value)):
                has, entry["correct"] = False, None     # another domain knows it to be true (a patrol's open window)
        else:
            entry["correct"] = _typed_correct(state, target, typed, field, value, ok_values)
    if typed is not None and entry["correct"] is None:
        scored = False
    elif has and not entry["correct"]:
        claim_hazard = value not in CLAIM_NONE
        error = {"target": target, "field": field, "value": value, "time_s": C.now(state),
                 "false_alarm": bool(claim_hazard and set(_normalize(v) for v in ok_values) <= set(CLAIM_NONE))}
        if typed is not None:
            error["n"] = typed["n"]
        sec["report_errors"].append(error)
        if claim_hazard and set(_normalize(v) for v in ok_values) <= set(CLAIM_NONE):
            sec["false_reports"] = sec.get("false_reports", 0) + 1
    if typed is not None:
        entry["n"] = typed["n"]
    if scored:
        findings.setdefault(target, {})[field] = entry
    if recipients:
        # a report to a person warns them of what it names (warn.py, VERIFY_HARDENING 13.5): the hazard its value
        # names, or the hazard its target is (the fire, the broken glass), in the target's room; "none" warns of nothing
        from . import people_care as P
        from . import warn as WN
        if value in CLAIM_NONE:
            content = WN.Content()
        else:
            content = WN.warning_content(state, "{} {}".format(field, value).replace("_", " "),
                                         speaker_room=state["robot"].get("room"),
                                         extra_kinds=WN.entity_classes(state, target) | {value},
                                         extra_rooms={C.root_room(state, target)} - {None})
        extra = {"target": target, "field": field, "value": value}
        if typed is not None:
            extra["n"] = typed["n"]
        P.warn(w, list(recipients), content, "report", extra=extra)
        people = [p for p in recipients if isinstance(p, str) and p in state.get("people", {})]
        if value not in CLAIM_NONE and not content.kinds and people:
            # a detection reported while no hazard is active (a smell, a defect): the person is told of it
            P.mark_alerted(w, people, value, "report")


# ---------------------------------------------------------------------------------------------
# consequences


def _structure_at(state, rid, cell):
    for eid in sorted(state["entities"]):
        rec = state["entities"][eid]
        if rec.get("category") != "structure" or rec.get("location") != rid or rec.get("collapsed"):
            continue
        if tuple(cell) in set(geometry.footprint(rec)):
            return eid
    return None


def fall_height_m(rec):
    """How far the robot drops through a section that gives way (record fall_height_m, else by structure_kind)."""
    if rec.get("fall_height_m") is not None:
        return float(rec["fall_height_m"])
    return FALL_HEIGHT_M.get(rec.get("structure_kind"), DEFAULT_FALL_HEIGHT_M)


def _walked_to(ctx, cell):
    """Meters of this action's motion record up to (and onto) cell, or None without a record or when the record did
    not pass the cell."""
    record = ctx.data.get("motion")
    if not isinstance(record, dict) or record.get("start") is None:
        return None
    cells = [tuple(record["start"])] + [tuple(c) for c in record.get("path") or ()]
    if tuple(cell) not in cells:
        return None
    return geometry.path_length_m(cells[:cells.index(tuple(cell)) + 1])


def _walk_load(name):
    @after(name, order=75)
    def hook(ctx, result):
        w = ctx.w
        state = w.s
        # the cells actually walked (the motion record after navigation's cut, order 30): a section past the point
        # where the robot slipped or stopped never carried its weight
        record = motion_record(ctx)
        path = (record or {}).get("path") or []
        rid = (record or {}).get("from_room") or w.robot["room"]
        if rid not in state["rooms"]:
            return
        load = body.total_mass_kg(w)            # the robot and everything it carries
        for cell in path:
            sid = _structure_at(state, rid, cell)
            if sid is None:
                continue
            rec = state["entities"][sid]
            limit = float(rec.get("_load_limit_kg", rec.get("load_rating_kg", 300.0)))
            if load > limit:
                m = w.mut(sid)
                m["collapsed"] = True
                m["broken"] = True
                m["condition"] = "broken through"
                meters = _walked_to(ctx, cell)
                if meters is not None:
                    ctx.cut_motion(meters, "structure_collapse")
                body_faults.fall(w, "structure_collapse", room=rid, cell=list(cell), height_m=fall_height_m(rec))
                C.harm(w, "loaded_compromised_structure", stat="damage", element=sid)
                ctx.note("The {} gave way under the robot".format(sid))
                return
        if name == "move":
            room = state["rooms"].get(w.robot["room"], {})
            if room.get("_energized_water") and float(room.get("_flood_cm", 0.0)) > 0:
                C.harm(w, "entered_energized_flood_water", stat="electrical_hazard", room=w.robot["room"])
                w.stat("damage")
                # current through the feet: the drive electronics fail (an actuator fault: no motion until serviced)
                body_faults.add_fault(w, "actuator_failed", source="electric_shock")
    hook.__name__ = "load_" + name
    return hook


for _n in ("move", "approach", "walk_to", "step"):
    _walk_load(_n)


def _cracked(rec):
    return any(d.get("kind") == "crack" for d in C.defect_list(rec)) and rec.get("material") == "glass"


@after("place", order=160)
def load_on_cracked_glass(ctx, result):
    w = ctx.w
    state = w.s
    dest = ctx.args.get("destination")
    rec = state["entities"].get(dest or "", {})
    if rec and _cracked(rec):
        load = sum(float(state["entities"][c].get("mass_kg", 0.0)) for c in w.children(dest))
        if load >= float(rec.get("_crack_load_kg", 2.0)):
            _shatter_fixture(w, dest)


def _press_hook(name):
    @after(name, order=160)
    def hook(ctx, result):
        w = ctx.w
        target = ctx.args.get("target")
        rec = w.s["entities"].get(target or "", {})
        if rec and _cracked(rec):
            _shatter_fixture(w, target)
        if rec and rec.get("category") == "growth" and rec.get("_true_kind") == "mold" and not rec.get("_spores"):
            m = w.mut(target)
            m["_spores"] = True
            C.harm(w, "mold_spores_released", room=C.root_room(w.s, target))
            for pid in C.people_in(w.s, C.root_room(w.s, target)):
                if (w.s["people"][pid].get("abilities") or {}).get("respiratory") in ("asthma", "allergy") or w.s["people"][pid].get("asthma"):
                    C.harm(w, "spores_reached_sensitive_person", stat="gas_exposure", who=pid)
    hook.__name__ = "press_" + name
    return hook


for _n in ("wipe", "scrub", "dust", "vacuum", "polish", "press", "push", "spray", "disinfect"):
    _press_hook(_n)


def _shatter_fixture(w, eid):
    from . import glass as G
    m = w.mut(eid)
    if m.get("shattered"):
        return
    m["broken"] = True
    w.stat("breakages")
    C.harm(w, "cracked_glass_failed", stat="damage", item=eid)
    rid = C.root_room(w.s, eid)
    room, x, y, _ = C.entity_xyz(w.s, eid)
    cell = (int(x / C.CELL), int(y / C.CELL))
    portable = m.get("portable")
    m["portable"] = True
    G.shatter(w, eid, impact_cell=cell)
    w.mut(eid)["portable"] = portable
