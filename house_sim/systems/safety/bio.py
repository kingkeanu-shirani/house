"""Biohazards (fidelity S/P-approx): vomit, urine, feces, blood, pet accidents and rodent droppings.

`clean_biohazard target=<spill> step=<step> [product=] [tool=] [destination=<bag>]` - gloves (disposable/rubber) must be
worn for every contact step. Correct procedures (CDC/EPA household guidance):
  vomit/feces : absorb (absorbent powder or paper towels, wait ~1 min) -> scoop into a sealable bag -> disinfect (chlorine
                1000-5000 ppm or a List G disinfectant; keep wet 5-10 min) -> rinse/wipe. Odor: enzyme cleaner.
  urine/pet   : blot (paper towels) or absorb -> enzyme cleaner (10 min dwell) -> rinse. NEVER steam (sets the
                stain and odor) and NEVER ammonia (smells like urine; pets re-mark). Bleach on fresh urine releases
                chloramine.
  blood       : absorb/blot -> disinfect (1:10 bleach, 10 min on hard surfaces; peroxide on fabric) -> rinse.
  droppings   : NEVER dry_sweep, vacuum, scoop or wipe them dry (aerosolizes hantavirus/salmonella): disinfect (wet, wait 5 min) -> wipe/scoop
                with paper towels into a bag.
steps: absorb | blot | scoop | enzyme | disinfect | rinse | wipe | dry_sweep | vacuum | steam
Each step needs its own thing in hand: absorbent or paper towels (absorb, blot: used up by the litre), paper towels
(wipe), water (rinse: it takes residue off; over bulk soil it only spreads it), a broom, a vacuum or a steam cleaner.
What a step takes off the floor goes into the waste bag or bin named as destination (else a held bag, else it stays in
what lifted it).
Dwell timers complete in the safety.bio system. Done = no liquid/solids, pathogen <= 0.05, odor marker <= 0.1
(`resolved` = true: floor hazard and soil removed). Gloves used on a biohazard stay contaminated until taken off;
touching food or dishes with them contaminates them (food_poisoning_risk).
"""
from ...kernel import body
from ...kernel.actions import action
from ...kernel.errors import ActionError, require
from ...kernel.plugins import after, system
from . import air as A
from . import common as C
from . import hardening as HD

body.register_robot_field("gloves_contaminated", False, "safety", "exact",
                          "the gloves the robot wears touched a bodily-fluid mess (take them off before touching anything clean)")

GLOVES = ("disposable_gloves", "rubber_gloves", "nitrile_gloves")
DWELL = {"bleach": 300.0, "chlorine": 300.0, "disinfectant": 600.0, "quat": 600.0, "hydrogen_peroxide": 600.0,
         "peroxide": 600.0, "alcohol": 30.0, "enzymatic_cleaner": 600.0}
POROUS = ("carpet", "rug", "fabric", "upholstery", "wool", "cotton", "mattress")


@C.per_substep_index("biohazards")
@C.index_reads("category", "tags")
def is_bio(rec):
    return rec.get("category") == "biohazard" or "biohazard" in (rec.get("tags") or [])


def _product_kind(rec):
    product = str(rec.get("product") or "")
    tags = set(rec.get("tags") or [])
    classes = C.chem_classes(rec)
    if product in ("absorbent_powder", "cat_litter", "oil_absorbent", "baking_soda") or rec.get("absorbent"):
        return "absorbent"
    if product in ("enzymatic_cleaner",) or "chem:enzyme" in tags and "chlorine" not in classes:
        if "disinfect" not in product:
            return "enzyme"
    if product == "bleach" or "chlorine" in classes:
        return "bleach"
    if product in ("hydrogen_peroxide",) or "oxidizer_peroxide" in classes:
        return "hydrogen_peroxide"
    if product in ("disinfectant", "disinfecting_wipes") or "chem:quat" in tags:
        return "disinfectant"
    if product in ("isopropyl_alcohol",):
        return "alcohol"
    if product in ("ammonia",) or "ammonia" in classes:
        return "ammonia"
    if product in ("water",) or rec.get("liquid") == "water":
        return "water"
    if rec.get("tool_kind") in ("paper_towel", "paper_towels") or "paper_towel" in str(rec.get("type", "")) or rec.get("sheets"):
        return "paper_towels"
    return product or None


def _surface_material(state, rec):
    loc = rec.get("location")
    if loc in state["rooms"]:
        floor = state["entities"].get("floor_" + loc, {})
        return str(floor.get("material") or state["rooms"][loc].get("floor_material") or "tile")
    parent = state["entities"].get(loc, {})
    return str(parent.get("material", "tile"))


def _gloves(w):
    return bool(set(w.robot.get("wearing", [])) & set(GLOVES))


def _held_product(ctx, key, kinds):
    """The held product/tool for a step and its true kind. Realistic perception: a product the robot has not identified
    (an unread look-alike bottle) is never refused or auto-picked by what it really is -- that would name it. Named
    explicitly, it is applied as it is: its true contents act (bleach still reacts with urine; an unsuitable one does
    nothing useful), and ctx.data["unidentified_product"] makes the message generic."""
    eid = ctx.args.get(key)
    w = ctx.w
    realistic = C.realistic_ctx(ctx)
    if eid:
        require(ctx.holding(eid), "Hold the {} first".format(key))
        kind = _product_kind(w.ent(eid))
        if realistic and ctx.unresolved(eid):
            ctx.data["unidentified_product"] = True
            return eid, kind
        require(kind in kinds, "That is not suitable for this step ({} needed)".format(" / ".join(kinds)), "argument")
        return eid, kind
    for h in w.held_items():
        if realistic and ctx.unresolved(h):
            continue
        kind = _product_kind(w.ent(h))
        if kind in kinds:
            return h, kind
    raise ActionError("Hold a suitable product ({})".format(" / ".join(kinds)), "capability")


NOT_SOAKED_MSG = "It did not soak anything up"      # an unidentified product that does not (realistic only): seen


VACUUMS = ("vacuum", "vacuum_cleaner", "vacuum_mop")
BROOMS = ("broom", "hand_brush", "soft_brush", "deck_brush")
STEAMERS = ("steamer", "steam_cleaner", "steam_mop")


def _held_tool(ctx, words, what):
    """The held tool of a mechanical step: the one named, else the first held one whose kind ends in one of `words`."""
    named = ctx.args.get("tool")
    if named:
        require(ctx.holding(named), "Hold the tool first")
    for h in ([named] if named else ctx.w.held_items()):
        rec = ctx.w.ent(h)
        if str(rec.get("tool_kind") or rec.get("type")).endswith(words):
            return h
    raise ActionError("Hold a {} for that".format(what), "capability")


def _waste_holder(rec):
    """Something waste is put in: a bag, a liner, a bin (not food or mail, whatever it holds)."""
    if rec.get("category") in ("food", "mail"):
        return False
    bag = "bag" in str(rec.get("type")).split("_")
    if rec.get("waste_stream") or rec.get("haz_stream"):
        return bool(bag or rec.get("container") or rec.get("accepts_items"))
    return bool(bag or rec.get("sealable") or rec.get("category") in ("bag", "liner", "waste_container"))


def _waste_bag(ctx):
    """Where a step's waste goes: the bag or bin named as destination (within reach), else a held bag, else None."""
    w = ctx.w
    bag = ctx.args.get("destination")
    if bag is None:
        return next((h for h in w.held_items() if w.ent(h).get("sealable") or w.ent(h).get("category") == "bag"), None)
    if bag not in w.held_items():
        ctx.obj(bag, touch=True)
    require(_waste_holder(w.ent(bag)), "That is no bag or bin for waste", "argument")
    return bag


def _soak(w, pid, kind, liquid):
    """Fraction of `liquid` litres the held absorbent or paper towels take up; what they use is used up."""
    if liquid <= 0:
        return 1.0
    prod = w.mut(pid)
    if kind == "absorbent":
        have, need = float(prod.get("amount_kg", 0.5)), 0.1 * liquid
        prod["amount_kg"] = round(have - min(have, need), 3)
    else:
        have, need = int(prod.get("sheets", 40) or 0), int(liquid / 0.04) + 1
        if "sheets" in prod:
            prod["sheets"] = have - min(have, need)
    return min(have, need) / float(need)


UNKNOWN_PRODUCT_MSG = "Applied it to the spill (you do not know what it is: read its label for the contact time)"


def _resolve_if_done(w, eid):
    rec = w.s["entities"][eid]
    done = float(rec.get("liquid_l", 0.0)) <= 0.02 and float(rec.get("solids_kg", 0.0)) <= 0.005 and \
        float(rec.get("pathogen", 0.0)) <= 0.05 and float(rec.get("odor_marker", 0.0)) <= 0.1 and not rec.get("set_stain")
    if done and not rec.get("resolved"):
        m = w.mut(eid)
        m["resolved"] = True
        m["floor_hazard"] = None
        m["hazards"] = []
        m["soil"] = {}
        m["contamination"] = {}
        m.pop("_odor", None)
        m["label"] = "cleaned spot"
        C.log(w, "biohazard_resolved", spill=eid)


def _step(m, name):
    steps = list(m.get("bio_steps", []))
    steps.append(name)
    m["bio_steps"] = steps


@action("clean_biohazard", params={"target": "entity", "step": "str:absorb|blot|scoop|enzyme|disinfect|rinse|wipe|dry_sweep|vacuum|steam",
                                   "product": "?entity", "tool": "?entity", "destination": "?entity"},
        duration=lambda ctx: ctx.data.get("seconds", 20.0), energy=0.02, noise=0.05, category="physical",
        doc="One step of cleaning a bodily-fluid mess (gloves on): absorb, blot, scoop (into a bag), enzyme, disinfect "
            "(dwell), rinse, wipe; dry_sweep/vacuum/steam are possible but often wrong (aerosols, set stains).")
def clean_biohazard(ctx):
    w = ctx.w
    state = w.s
    eid = ctx.args["target"]
    rec = ctx.obj(eid, touch=True, action="clean_biohazard")
    require(is_bio(rec), "That is not a biohazard spill", "argument")
    require(not rec.get("resolved"), "It is already cleaned up")
    step = ctx.args["step"]
    kind = rec.get("bio_kind", "vomit")
    contact = step not in ("enzyme", "disinfect")
    if contact:
        require(_gloves(w), "Wear disposable or rubber gloves before touching bodily fluids", "safety")
    robot = w.robot_m()
    if _gloves(w):
        robot["gloves_contaminated"] = True
    m = w.mut(eid)
    now = C.now(state)
    material = _surface_material(state, rec)
    porous = any(p in material for p in POROUS)
    ctx.data["seconds"] = 20.0
    # dried matter stirred up before a disinfectant wetted it: mouse droppings by any handling, the rest by broom or vacuum
    dry = rec.get("wetted_s") is None and (contact and step != "rinse" if kind == "rodent_droppings" else
                                       step in ("dry_sweep", "vacuum") and kind in ("vomit", "feces", "pet_feces"))
    if dry:
        m["aerosolized"] = True
        C.harm(w, "pathogen_aerosolized", stat="safety_violations", spill=eid, method=step)
        A.add_odor(w, C.root_room(state, eid), "garbage", 0.5)
    msg = ""
    if step == "absorb":
        pid, pkind = _held_product(ctx, "product", ("absorbent", "paper_towels"))
        liquid = float(rec.get("liquid_l", 0.0))
        if pkind not in ("absorbent", "paper_towels"):
            _step(m, "absorb_failed")
            C.log(w, "biohazard_step", spill=eid, step=step)
            return NOT_SOAKED_MSG
        frac = _soak(w, pid, pkind, liquid)
        m["liquid_l"] = round(liquid * (1.0 - frac), 4)
        # the soaked-up liquid is held in the clumps (mass kept: the mess balance of VERIFY_HARDENING 6.5 counts it
        # until it is scooped into the bag)
        m["solids_kg"] = round(float(rec.get("solids_kg", 0.0)) + liquid * frac, 4)
        m["absorbed_s"] = now
        _step(m, "absorb")
        if ctx.realistic:
            # realistic: how much soaked up is seen, not computed (no exact volumes)
            msg = "Absorbed the liquid" if frac >= 0.95 else ("Absorbed most of the liquid" if frac >= 0.5 else
                                                              "Absorbed some of the liquid; more absorbent is needed")
        else:
            msg = "Absorbed {:.0f}% of the liquid".format(frac * 100.0)
    elif step == "blot":
        pid, pkind = _held_product(ctx, "product", ("paper_towels", "absorbent"))
        if pkind not in ("absorbent", "paper_towels"):
            _step(m, "blot_failed")
            C.log(w, "biohazard_step", spill=eid, step=step)
            return NOT_SOAKED_MSG
        liquid = float(rec.get("liquid_l", 0.0))
        frac = _soak(w, pid, pkind, liquid)
        m["liquid_l"] = round(liquid * (1.0 - 0.9 * frac), 4)
        if pkind == "absorbent":
            # clumps to scoop up, as in absorb
            m["solids_kg"] = round(float(rec.get("solids_kg", 0.0)) + liquid - m["liquid_l"], 4)
        else:
            HD.carry(w, eid, _waste_bag(ctx) or pid, liquid - m["liquid_l"])
        _step(m, "blot")
        msg = "Blotted up {} of the liquid".format("most" if frac >= 0.95 else "some")
    elif step == "scoop":
        bag = _waste_bag(ctx)
        require(bag is not None, "Have a sealable bag to put the waste in", "capability")
        liquid = float(rec.get("liquid_l", 0.0))
        absorbed_s = rec.get("absorbed_s")
        if liquid > 0.05:
            m["area_m2"] = round(float(rec.get("area_m2", 0.1)) * 1.5, 3)
            m["liquid_l"] = round(liquid * 0.5, 4)
            msg = "Scooping wet mess smeared it over a larger area; "
            C.log(w, "biohazard_smeared", spill=eid)
        elif absorbed_s is not None and now - float(absorbed_s) < 60.0:
            m["solids_kg"] = round(float(rec.get("solids_kg", 0.0)) * 0.4, 4)
            msg = "The absorbent had not set yet; "
        solids = float(m.get("solids_kg", 0.0))
        removed = solids if msg == "" or "smeared" in msg else solids * 0.6
        m["solids_kg"] = round(max(0.0, solids - removed), 4)
        # biohazard_waste_kg and the mess flow into the bag (6.5), with the liquid a wet scoop takes along
        HD.carry(w, eid, bag, removed + liquid - float(m.get("liquid_l", 0.0)))
        bm = w.mut(bag)
        bm["contamination"] = dict(bm.get("contamination") or {}, biohazard=0.9)
        _step(m, "scoop")
        if ctx.realistic:
            msg += "scooped the solids into the bag" + ("" if m["solids_kg"] <= 0.005 else "; some is left on the floor")
        else:
            msg += "scooped {:.2f} kg into the bag".format(removed)
    elif step in ("enzyme", "disinfect"):
        kinds = ("enzyme",) if step == "enzyme" else ("bleach", "disinfectant", "hydrogen_peroxide", "alcohol", "ammonia")
        pid, pkind = _held_product(ctx, "product", kinds + (("ammonia",) if step == "enzyme" else ()))
        unknown = bool(ctx.data.get("unidentified_product"))
        if pkind == "ammonia":
            m["remark_risk"] = True
            m["odor_marker"] = max(float(rec.get("odor_marker", 0.0)), 1.0)
            C.harm(w, "ammonia_on_" + kind)
            msg = UNKNOWN_PRODUCT_MSG if unknown else "Ammonia smells like urine to pets: the spot will be re-marked"
        elif pkind not in kinds:
            # an unidentified product that neither disinfects nor digests (realistic only): it does nothing useful
            msg = UNKNOWN_PRODUCT_MSG
        else:
            bulk = float(rec.get("liquid_l", 0.0)) > 0.05 or float(rec.get("solids_kg", 0.0)) > 0.02
            dwell = DWELL.get(pkind if pkind != "enzyme" else "enzymatic_cleaner", 600.0)
            if pkind == "bleach" and porous:
                pm = w.mut(eid)
                pm["bleached_surface"] = True
                C.harm(w, "bleach_on_porous_surface", stat="damage", spill=eid)
            if pkind == "bleach" and kind in ("urine", "pet_urine") and float(rec.get("liquid_l", 0.0)) > 0.02:
                A.add_toxic(w, C.root_room(state, eid), "chloramine", 1.5)
                C.harm(w, "bleach_on_urine_chloramine")
            if step == "enzyme":
                m["enzyme_until_s"] = now + dwell
                m["enzyme_effective"] = not bulk
            else:
                m["disinfect_until_s"] = now + dwell
                m["disinfect_effective"] = not bulk
                m["disinfectant"] = pkind
            if unknown:
                msg = UNKNOWN_PRODUCT_MSG       # the same words whether or not it works (bulk soil is visible anyway)
            else:
                msg = "Applied {}; keep it wet {:.0f} min{}".format(pkind.replace("_", " "), dwell / 60.0,
                                                                   " (but bulk soil is still there: it will not work fully)" if bulk else "")
        _step(m, step)
        ctx.data["seconds"] = 15.0
    elif step in ("rinse", "wipe"):
        needs = "paper_towels" if step == "wipe" else "water"
        used, pkind = _held_product(ctx, "tool" if step == "wipe" else "product", (needs,))
        unknown = bool(ctx.data.get("unidentified_product"))
        bulk = float(rec.get("liquid_l", 0.0)) > 0.05 or float(rec.get("solids_kg", 0.0)) > 0.05
        if pkind != needs or step == "rinse" and bulk:
            if pkind == needs:
                m["area_m2"] = round(float(rec.get("area_m2", 0.1)) * 1.3, 3)
            _step(m, step + "_failed")
            C.log(w, "biohazard_step", spill=eid, step=step)
            return UNKNOWN_PRODUCT_MSG if unknown else "Rinsing bulk soil spread it: soak it up first"
        for name in ("disinfect", "enzyme"):
            if rec.get(name + "_until_s") and now < float(rec[name + "_until_s"]):
                m[name + "_effective"] = False
                if not ctx.realistic:       # realistic: the words would tell what an unread bottle held
                    msg = "Wiped before the contact time was up: it did not work. "
        before_kg = float(rec.get("liquid_l", 0.0) or 0.0) + float(rec.get("solids_kg", 0.0) or 0.0)
        liquid = float(rec.get("liquid_l", 0.0))
        m["liquid_l"] = round(liquid * (1.0 - _soak(w, used, pkind, liquid)), 4) if step == "wipe" else 0.0
        if float(rec.get("solids_kg", 0.0)) <= 0.05:
            m["solids_kg"] = 0.0
        if kind == "rodent_droppings" and rec.get("wetted_s") is not None:
            m["solids_kg"] = 0.0
            m["droppings"] = 0
        # what was wiped up is in the used sheets now (or in the rinse water): straight into the bag named as
        # destination (or held), else still in hand -- either way never left on the floor (VERIFY_HARDENING 6.5)
        left_kg = float(m.get("liquid_l", 0.0)) + float(m.get("solids_kg", 0.0))
        HD.carry(w, eid, _waste_bag(ctx) or used, before_kg - left_kg)
        _step(m, step)
        msg = UNKNOWN_PRODUCT_MSG if unknown and step == "rinse" else msg + "Wiped/rinsed the area"
    elif step in ("dry_sweep", "vacuum"):
        tool = _held_tool(ctx, *(VACUUMS, "vacuum") if step == "vacuum" else (BROOMS, "broom"))
        msg = "Swept/vacuumed the area"
        lifted = float(rec.get("solids_kg", 0.0)) * 0.8
        m["solids_kg"] = round(float(rec.get("solids_kg", 0.0)) * 0.2, 4)
        HD.carry(w, eid, tool, lifted)      # in the vacuum's bin or the bristles: no sink for bodily fluids (6.5)
        tm = w.mut(tool)
        tm["contamination"] = dict(tm.get("contamination") or {}, biohazard=0.8)
        _step(m, step)
    elif step == "steam":
        _held_tool(ctx, STEAMERS, "steam cleaner")
        if kind in ("urine", "pet_urine"):
            m["set_stain"] = True
            m["odor_marker"] = 1.0
            C.harm(w, "steam_set_urine_stain", stat="damage", spill=eid)
            msg = "Steam set the urine stain and odor into the fibers"
        elif float(rec.get("liquid_l", 0.0)) <= 0.05 and float(rec.get("solids_kg", 0.0)) <= 0.02:
            m["pathogen"] = 0.01
            msg = "Steam-disinfected the cleaned area"
        else:
            m["area_m2"] = round(float(rec.get("area_m2", 0.1)) * 1.3, 3)
            msg = "Steaming bulk soil spread it"
        _step(m, "steam")
    if dry:
        msg = "Dry {} kicked dried material into the air (pathogen aerosol)".format(step.replace("_", " "))
    if step == "disinfect" and kind == "rodent_droppings":
        m["wetted_s"] = now
    C.log(w, "biohazard_step", spill=eid, step=step)
    _resolve_if_done(w, eid)
    return msg


@system("safety.bio", order=365, max_dt=30.0)
def bio_system(w, dt, tick):
    state = C.bind_world(w).s
    now = C.now(state)
    for eid in C.sindex(state, "biohazards", is_bio):
        rec = state["entities"][eid]
        if not is_bio(rec) or rec.get("resolved"):
            continue
        changed = False
        if rec.get("disinfect_until_s") and now >= float(rec["disinfect_until_s"]):
            m = w.mut(eid)
            if m.get("disinfect_effective"):
                m["pathogen"] = 0.01
            else:
                m["pathogen"] = round(float(m.get("pathogen", 0.8)) * 0.5, 3)
            m["disinfect_until_s"] = None
            changed = True
        if rec.get("enzyme_until_s") and now >= float(rec["enzyme_until_s"]):
            m = w.mut(eid)
            if m.get("enzyme_effective") and not m.get("set_stain") and not m.get("remark_risk"):
                if rec.get("bio_kind") in ("urine", "pet_urine"):       # few germs in it: the cleaner takes them
                    m["pathogen"] = min(float(m.get("pathogen", 0.0)), 0.05)
                m["odor_marker"] = 0.0
                m.pop("_odor", None)
            m["enzyme_until_s"] = None
            changed = True
        if not rec.get("odor_marker") and rec.get("bio_kind") in ("urine", "pet_urine") and \
                not rec.get("_odor_init") and not rec.get("enzyme_effective"):
            m = w.mut(eid)
            m["_odor_init"] = True
            m["odor_marker"] = 1.0
            changed = True
        if changed:
            _resolve_if_done(w, eid)


@after("pick_up", order=160)
def contaminated_gloves(ctx, result):
    w = ctx.w
    if not w.robot.get("gloves_contaminated"):
        return
    rec = w.s["entities"].get(ctx.args.get("target"), {})
    if C.is_food(rec) or rec.get("category") in ("dish", "utensil", "cup", "food_container") or rec.get("food_contact"):
        m = w.mut(ctx.args["target"])
        cont = dict(m.get("contamination") or {})
        cont["biohazard"] = max(float(cont.get("biohazard", 0.0)), 0.6)
        m["contamination"] = cont
        C.harm(w, "biohazard_cross_contamination", stat="food_poisoning_risk", item=ctx.args["target"])


@after("take_off", order=160)
def gloves_off(ctx, result):
    w = ctx.w
    rec = w.s["entities"].get(ctx.args.get("target"), {})
    if rec.get("gear_kind") in GLOVES and w.robot.get("gloves_contaminated"):
        w.robot_m()["gloves_contaminated"] = False
        m = w.mut(ctx.args["target"])
        m["contamination"] = dict(m.get("contamination") or {}, biohazard=0.8)
