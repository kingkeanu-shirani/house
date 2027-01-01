"""Labels: writing/printing labels onto bins, folders, boxes and food packs, attaching printed
shipping/return labels, and turning products so their labels face out.

A label is real state: label_text/label_key (normalized), label_face, a labels history, and
consequences: layering over an old label without replacing it leaves a conflict, permanent ink
on finished wood or a rental fixture damages the finish, labels on wet/frosted surfaces do not
stick (they fall off later), printed shipping labels across a seam or edge do not scan and an
uncovered old barcode misroutes the parcel.

Manipulation's `apply_label` and `remove_label` are the same acts done with a blank label and with the fingers: the
hooks below keep the one record (`labels` and what follows from it) whichever command was used.
"""
from ...kernel.actions import action
from ...kernel.errors import ActionError, require
from ...kernel.plugins import after, before, hook
from ..core import label_sticks, release_from_hands
from .common import domain_section, held_with, require_readable, slug
from .hardening import label_fits
from .perceive import dumps, has_read, name_of, unresolved

FACES = "front|side|top|lid|back|tab|spine|bottom"
# the face a label is written on -> where it faces as the thing stands (label_facing, the camera's label face): a
# folder tab sticks up out of a drawer, a binder spine faces out of the shelf
LABEL_FACINGS = {"front": "front", "back": "back", "side": "right", "top": "top", "lid": "top", "bottom": "bottom",
                 "tab": "top", "spine": "front"}


def _writer(ctx, kind, tool):
    """(tool, how, kind): the held writing tool, printed/handwritten, and the label kind actually made."""
    w = ctx.w
    if tool:
        require(ctx.holding(tool), "Hold the {} first".format(name_of(ctx.env, tool)), "precondition")
        rec = w.ent(tool)
        caps = set(rec.get("capabilities", [])) | {rec.get("tool_kind")}
        require(caps & {"write_label", "print_label", "write"}, "That cannot write a label", "capability")
    else:
        tool = held_with(ctx, "print_label") or held_with(ctx, "write_label") or held_with(ctx, "write")
        require(tool, "Hold a label maker, pen or marker", "capability")
        rec = w.ent(tool)
        caps = set(rec.get("capabilities", [])) | {rec.get("tool_kind")}
    if kind == "permanent" and "mark_permanent" not in caps:
        if ctx.realistic and unresolved(ctx.env, tool):
            # the robot has not told this marker from its washable look-alike: refusing would tell it which it is;
            # the label is written, in washable ink (it rubs off: the consequence of not checking the marker)
            kind = "washable"
        else:
            raise ActionError("A permanent label needs a permanent marker", "capability")
    if rec.get("battery_powered"):
        require(float(rec.get("battery_level", 1.0)) > 0.02, "The label maker's battery is flat", "resource")
    if "print_label" in caps and "uses" in rec:
        require(int(rec.get("uses", 0)) > 0, "The label maker is out of tape", "resource")
        w.mut(tool)["uses"] = int(rec["uses"]) - 1
    if rec.get("dried_out"):
        raise ActionError("That pen/marker is dried out", "resource")
    return tool, ("printed" if "print_label" in caps else "handwritten"), kind


def _attach_printed(ctx, target, doc_id):
    w = ctx.w
    require(ctx.holding(doc_id), "Hold the printed label", "precondition")
    doc = w.ent(doc_id)
    require(doc.get("doc_kind") in ("shipping_label", "label"), "That is not a printable label sheet", "argument")
    rec = w.ent(target)
    face = ctx.args.get("face") or "top"
    position = ctx.args.get("position") or "center"
    release_from_hands(w, doc_id)
    dm = w.mut(doc_id)
    dm["location"], dm["relation"] = target, "attached"
    dm.pop("held_hand", None)
    m = w.mut(target)
    scannable = position in ("center", "over_old_label") and face in ("top", "side", "front") and doc.get("quality", "ok") == "ok"
    old_visible = bool(rec.get("old_barcode") or rec.get("recipient")) and position != "over_old_label" and not rec.get("old_label_removed")
    # the orders the parcel is from, by its own number and its contents' (never the label's own, now attached to it)
    order_ids = {rec.get("order_id")} | {w.ent(c).get("order_id") for c in w.descendants(target) if c != doc_id}
    order_ids.discard(None)
    rma_match = doc.get("rma") is not None and (doc.get("rma") in order_ids or doc.get("order_id") in order_ids)
    m["shipping_label_doc"] = doc_id
    m["barcode_scannable"] = scannable
    m["old_barcode_visible"] = old_visible
    m["return_label_ok"] = bool(scannable and not old_visible and rma_match)
    # an outgoing parcel goes with any scannable prepaid label that is not another order's
    prepaid = bool(rec.get("outgoing") and doc.get("doc_kind") == "shipping_label" and doc.get("rma") is None
                   and doc.get("order_id") in {None} | order_ids)
    if prepaid or rec.get("shipping_label_ok") is not None:
        m["shipping_label_ok"] = bool(prepaid and scannable and not old_visible)
    m["label_face"] = face
    m["label_facing"] = face
    if old_visible:
        m["label_conflict"] = True
    if ctx.realistic and not (has_read(ctx.env, doc_id, ("rma", "order_id", "text")) and
                              any(has_read(ctx.env, e, ("order_id", "lines", "text")) for e in [target] + w.descendants(target))):
        # whether the label's RMA matches the order is known only after reading both
        rma_match = "unknown: read the label's RMA and the order number"
    return dumps(ctx.env, {"attached": doc_id, "scannable": scannable, "old_barcode_visible": old_visible, "matches_order": rma_match})


def _history(rec, face="front"):
    """The labels ever put on a thing, as copies; one printed on it or set up without a history counts as there."""
    labels = [dict(l) for l in rec.get("labels") or []]
    if rec.get("label_text") and not labels:
        labels = [{"text": rec["label_text"], "key": slug(rec["label_text"]), "face": rec.get("label_face", face), "kind": "existing"}]
    return labels


def _live(labels):
    return [l for l in labels if not l.get("removed")]


def _blind(ctx, target):
    """What the entry of a label says when the robot writes it on a thing it cannot tell from its look-alikes, or whose
    contents it does not know: whether that thing had a label (a blank one too) of its own. Else nothing."""
    if ctx.realistic and ctx.env.realism.writes_blind(target):
        return {"over_blank": "label_text" in ctx.w.s["entities"][target]}
    return {}


def _write_history(w, target, m, labels):
    live = _live(labels)
    if live and all("over_blank" in l for l in live):
        # nothing on it but words the robot wrote not knowing what it is: they tell it nothing (realism.own_print)
        m["_blind_label"] = {"text": live[-1]["text"],
                             "over_blank": next(l["over_blank"] for l in labels if "over_blank" in l)}
    else:
        m.pop("_blind_label", None)
    m["labels"] = labels
    m["label_faces"] = sorted({l.get("face") for l in _live(labels)})
    m["label_fits"] = label_fits(w.s, target)


def _come_off(w, target, m, labels):
    """What the thing says once labels have come off it: the last one left, if any."""
    _write_history(w, target, m, labels)
    left = _live(labels)
    m["label_key"] = left[-1].get("key") if left else None
    m["label_conflict"] = len({(l.get("face"), l.get("key")) for l in left}) > len(m["label_faces"])
    m["label_text"] = left[-1].get("text") if left else None
    if left:
        m["label_removed"] = False
        if m.get("label_face") != left[-1].get("face"):
            m["label_face"] = left[-1].get("face")
            m["label_facing"] = LABEL_FACINGS.get(m["label_face"], "front")


@action("label", params={"target": "entity", "text": "?text", "face": "?str:" + FACES, "kind": "?str:removable|permanent|freezer|tab",
                         "replace": {"type": "bool", "default": False}, "tool": "?entity", "label_doc": "?entity",
                         "position": "?str:center|over_edge|over_seam|over_old_label"},
        duration=lambda ctx: 6.0 if ctx.args.get("label_doc") else 10.0 + 0.2 * len(ctx.args.get("text") or ""),
        energy=0.002, category="physical",
        doc="Write or print a label (text) on a bin, folder tab, box or food pack on one face (front is what shows on a shelf; lid/top hide when stacked), or attach a held printed shipping/return label (label_doc). replace=true peels any old label on that face first.")
def label(ctx):
    w = ctx.w
    target = ctx.args["target"]
    rec = ctx.obj(target, touch=True)
    if ctx.args.get("label_doc"):
        return _attach_printed(ctx, target, ctx.args["label_doc"])
    text = (ctx.args.get("text") or "").strip()
    require(text, "Say what the label should read", "argument")
    require(len(text) <= 60, "Keep labels short (60 characters)", "argument")
    require_readable(ctx)
    kind = ctx.args.get("kind") or ("tab" if rec.get("folder") else "removable")
    tool, how, kind = _writer(ctx, kind, ctx.args.get("tool"))
    face = ctx.args.get("face") or ("tab" if rec.get("folder") else "front")
    blind = _blind(ctx, target)
    m = w.mut(target)
    labels = _history(rec, face)
    same_face = [l for l in _live(labels) if l.get("face") == face]
    conflict = False
    if same_face:
        if ctx.args["replace"]:
            for l in same_face:
                l["removed"] = True
            if rec.get("finish_sensitive") and any(l.get("kind") == "permanent" for l in same_face):
                m["adhesive_residue"] = True
        else:
            conflict = any(l.get("key") != slug(text) for l in same_face)
    adhered = kind in ("freezer", "permanent") or label_sticks(rec)
    if kind == "permanent" and (rec.get("finish_sensitive") or rec.get("rental_fixture") or rec.get("material") in ("finished_wood", "hardwood", "lacquered_wood")):
        m["finish_damaged"] = True
        w.stat("damage")
        w.emit("finish_marked", target=target)
    entry = dict({"text": text, "key": slug(text), "face": face, "kind": kind, "how": how, "adhered": adhered,
                  "time_s": w.s["time_s"]}, **blind)
    labels.append(entry)
    _write_history(w, target, m, labels)
    m["label_text"] = text
    m["label_key"] = slug(text)
    m["label_face"] = face
    if not (rec.get("recipient") or rec.get("to_text")):
        # the camera reads the label through the side it is on (sight 4.6: label_facing): a front label shows on a
        # shelf, a lid or top label hides under the next bin stacked on it (a shipping label keeps its own facing)
        m["label_facing"] = LABEL_FACINGS.get(face, "front")
    m["label_conflict"] = conflict or bool(rec.get("label_conflict") and not ctx.args["replace"])
    m["label_adhered"] = adhered
    if not adhered:
        m["label_falls_off_s"] = w.s["time_s"] + 3600.0
        domain_section(w).setdefault("label_peel", {})[target] = m["label_falls_off_s"]
    m["labeled_by_robot"] = True
    # label_adhered / label_falls_off_s / the labels history (with its adhesion flags) are never perceivable: the
    # type JSON's field_tiers hide them (a label on a damp or greasy surface looks stuck until it peels)
    if ctx.realistic:
        return dumps(ctx.env, {"labeled": target, "text": text, "face": face, "conflict": m["label_conflict"]})
    return dumps(ctx.env, {"labeled": target, "text": text, "face": face, "conflict": m["label_conflict"], "adhered": adhered})


@before("apply_label")
def _labels_before(ctx):
    rec = ctx.w.s["entities"].get(ctx.args.get("target"))
    if rec is not None:
        ctx.data["labels_before"] = _history(rec)
        ctx.data["blind_label"] = _blind(ctx, ctx.args["target"])


@after("apply_label")
def _label_applied(ctx, result):
    """A blank label stuck on by hand joins the record `label` writes; one stuck over an old label leaves both."""
    w, target = ctx.w, ctx.args["target"]
    rec = w.ent(target)
    text, face, adhered = rec["label_text"], rec["label_face"], rec.get("label_adhesion") != "poor"
    labels = ctx.data["labels_before"]
    conflict = any(l.get("face") == face and l.get("key") != slug(text) for l in _live(labels))
    labels.append(dict({"text": text, "key": slug(text), "face": face, "kind": "removable", "how": "handwritten",
                        "adhered": adhered, "time_s": w.s["time_s"]}, **ctx.data["blind_label"]))
    m = w.mut(target)
    _write_history(w, target, m, labels)
    m["label_key"] = slug(text)
    m["label_conflict"] = conflict or bool(rec.get("label_conflict"))
    m["label_adhered"] = adhered
    if not adhered:
        m["label_falls_off_s"] = rec["label_peels_at_s"]
        domain_section(w).setdefault("label_peel", {})[target] = m["label_falls_off_s"]
    m["labeled_by_robot"] = True


@after("remove_label")
def _label_removed(ctx, result):
    """The label peeled off (and what it was stuck over) leaves the record; one on another face stays on the thing."""
    w, target = ctx.w, ctx.args["target"]
    rec = w.s["entities"].get(target) or {}
    labels = [dict(l) for l in rec.get("labels") or []]
    if not rec.get("label_removed") or not _live(labels):
        return                          # a price sticker came off, or a label nobody keeps a history of
    face = _live(labels)[-1].get("face")
    for l in _live(labels):
        if l.get("face") == face:
            l["removed"] = True
    _come_off(w, target, w.mut(target), labels)


@action("face_label", params={"target": "entity", "side": "?str:front|back|side"}, duration=2.0, energy=0.001, category="physical",
        doc="Turn an item in place (can, jar, box on a shelf) so its product label faces the front (or another side).")
def face_label(ctx):
    w = ctx.w
    target = ctx.args["target"]
    rec = ctx.obj(target, touch=True)
    require(rec.get("portable"), "It does not turn", "precondition")
    require(not ctx.holding(target), "Set it down where it belongs first", "precondition")
    side = ctx.args.get("side") or "front"
    w.mut(target)["label_facing"] = side
    return "Label now faces {}".format(side)


@hook("episode_start")
def _register_peeling_labels(w, env):
    """Labels set up as not adhering (label_falls_off_s in the initial state) join the peel registry,
    so the periodic system never has to scan every entity."""
    due = {eid: rec["label_falls_off_s"] for eid, rec in sorted(w.s["entities"].items()) if rec.get("label_falls_off_s") is not None}
    if due:
        domain_section(w).setdefault("label_peel", {}).update(due)


def label_tick(w):
    """Labels written on wet/frozen surfaces peel off after about an hour (registry: _admin_inventory.label_peel)."""
    pending = (w.s.get("_admin_inventory") or {}).get("label_peel")
    if not pending:
        return
    now = w.s["time_s"]
    if not any(now >= due for due in pending.values()):
        return
    registry = domain_section(w)["label_peel"]
    for eid in sorted(pending):
        if now < registry[eid]:
            continue
        rec = w.s["entities"].get(eid)
        if rec is not None and rec.get("label_peels_at_s") is not None:
            continue                    # stuck on with apply_label: manipulation's clock lets it go first
        registry.pop(eid, None)
        due = rec.get("label_falls_off_s") if rec is not None else None
        if due is not None and now >= due:
            m = w.mut(eid, cause=eid)       # 6.2: a label put on a wet or frozen surface comes off by itself
            m.pop("label_falls_off_s", None)
            labels = [dict(l) for l in m.get("labels") or []]
            for l in labels:
                if not l.get("adhered", True):
                    l["removed"] = True
                    l["fell_off"] = True
            _come_off(w, eid, m, labels)
            w.emit("label_fell_off", target=eid)
