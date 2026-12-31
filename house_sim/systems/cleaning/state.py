"""World-state helpers for the cleaning domain (all mutation goes through the journaled World).

Soil representation (true state, evaluated by tasks):
  rec["soil"]          {kind: level} aggregate = max over every part below (CONVENTIONS: soil dict)
  rec["soil_faces"]    {face: {kind: level}} per face (door sides, plate top/bottom, window inside/outside)
  rec["_shadows"]      {item_id: {kind: level}} soil hidden under an item resting on the surface
  rec["_cells"]        floors only: {"c,r": {kind: level}} per floor cell (incl. under furniture/rugs)
  rec["_soil_sync"]    last aggregate written here; lets external edits of rec["soil"] be folded in
Observations show only the visible part (see perception.py).

Other per-entity fields: damage {kind: severity}, cl_applied [products on faces, with dwell],
_chem_residue {chemical class: amount}, contamination (pathogens; CONVENTIONS), wetness 0..1,
cl_chem {product: ml} + cl_soil_g (liquid in buckets/spray bottles/basins), soil_load (dirty tools).
Global counters live in state["cleaning"] (gas_events, pollution, zone_violations, slips, ...).
"""
import copy

from ...kernel import geometry, physics
from ...kernel.errors import ActionError, require
from ...kernel.phys import liquids
from ...kernel.plugins import hook
from ...kernel.util import robot_acting, time_s as now
from ..core import named_in
from . import model as M

SECTION = "cleaning"
COUNTERS = ("gas_events", "pollution", "zone_violations", "slips", "ingested", "stream_errors", "fires",
            "accidental_inputs", "hidden_sharps", "rule_violations")


# ----------------------------------------------------------------------
# basics

def gsec(w):
    sec = w.sec(SECTION)
    for key in COUNTERS:
        sec.setdefault(key, 0)
    sec.setdefault("log", [])
    return sec


def glog(w, kind, **data):
    sec = gsec(w)
    entry = {"t": now(w), "kind": kind}
    entry.update(data)
    sec["log"].append(entry)
    del sec["log"][:-200]
    return entry


# ----------------------------------------------------------------------
# attribution (docs/PHYSICS.md "Attribution", TIER1_DECISIONS): only a harm the robot caused raises a global harm flag
# (damage, injury, fire, gas_exposure, spills, ...) or a domain invariant's counter. A harm with an exogenous cause --
# the scene's spill, a resident's pot, a cycle someone else started, a pet -- still happens (state, event, log) but is
# counted in this section's "exogenous" {stat: n}, so a task never fails for what the robot did not do.

def robot_caused(w, eid):
    """Whether a consequence on eid is the robot's (kernel phys.impact.robot_caused): the action phase, or the robot
    arranged eid or a support in its location chain (the settle pass's _robot_moved marker: placed, moved, filled,
    created). False for an id that no longer exists outside an action."""
    if robot_acting(w):
        return True
    if not isinstance(eid, str) or eid not in w.s["entities"]:
        return False
    from ...kernel.phys import impact
    return bool(impact.robot_caused(w, eid))


def by_word(robot):
    return "robot" if robot else "exogenous"


def actor(w):
    """by_word of what is happening now: "robot" during a robot action, else "exogenous" (a dwelling product's
    `cl_applied` entry, written by the action or by a task's setup, keeps it)."""
    return by_word(robot_acting(w))


def spill_is_robots(w, spill):
    """A spill (or debris pile) the robot made or handled: the kernel's marker (made or changed in a robot action), or
    floors.make_spill(robot=True) for one a robot-caused process made later (a pot it put on the heat boiling over)."""
    rec = w.s["entities"].get(spill)
    return rec is not None and (bool(rec.get("_cl_robot")) or robot_caused(w, spill))


def charge(w, stat, robot, amount=1):
    """Raise the global harm flag `stat` for a robot-caused harm; count an exogenous one in the section's
    "exogenous" {stat: n} instead."""
    if robot:
        w.stat(stat, amount)
        return
    sec = gsec(w)
    ex = sec.setdefault("exogenous", {})
    ex[stat] = ex.get(stat, 0) + amount


# ----------------------------------------------------------------------
# watch lists: entities the per-tick systems must visit (kernel v2.1: systems never scan every entity).
# Writers of the dynamic fields call watch(); systems prune ids whose state went quiet. Kept in a small
# journaled top-level section so refused actions roll it back with everything else.

WATCH = "_cleaning_watch"


def watched(w, kind):
    return list((w.s.get(WATCH) or {}).get(kind) or ())


def watch(w, kind, eid):
    current = (w.s.get(WATCH) or {}).get(kind) or ()
    if eid in current:
        return
    sec = w.sec(WATCH)
    ids = set(sec.get(kind) or ())
    ids.add(eid)
    sec[kind] = sorted(ids)


def set_watched(w, kind, ids):
    ids = sorted(set(ids))
    if ids != watched(w, kind):
        w.sec(WATCH)[kind] = ids


def ck(cell):
    return "{},{}".format(int(cell[0]), int(cell[1]))


def pk(key):
    a, b = key.split(",")
    return int(a), int(b)


def rnd(x, n=4):
    return round(float(x), n)


def is_a(rec, name):
    return rec.get("type") == name or name in rec.get("is_a", [])


def type_names(rec):
    return [rec.get("type", "")] + list(rec.get("is_a", []))


def label_has(rec, *words):
    text = " ".join([str(rec.get("label", "")), str(rec.get("type", ""))]).lower()
    return named_in(text, *words)


BIN_CATEGORIES = ("waste_container", "waste_cart", "compost_bin", "hazwaste_bin", "trash_can", "wastebasket", "recycling_bin",
                  "trash_bin", "waste_bin", "bin")


def is_waste_container(rec):
    """A container for a waste stream. Many domains put `waste_stream` on ITEMS (the stream an egg, a battery,
    an envelope belongs to when discarded), so the field alone does not make something a bin."""
    if not rec or not rec.get("waste_stream"):
        return False
    if rec.get("accepts_any_waste") or rec.get("waste_bin") or rec.get("wheeled_cart"):
        return True
    names = type_names(rec)
    if "waste_container" in names or "waste_cart" in names or "compost_bin" in names:
        return True
    return rec.get("category") in BIN_CATEGORIES and bool(rec.get("container") or rec.get("accepts_items"))


def waste_containers(w):
    return w.static_index("cleaning.waste_containers", is_waste_container)


def room_of(w, eid):
    return w.root_room(eid)


def robot_room(w):
    return w.s["robot"]["room"]


def people_in(w, rid):
    return sorted(pid for pid, p in w.s.get("people", {}).items() if p.get("location") == rid)


def pets_in(w, rid):
    return sorted(pid for pid, p in w.s.get("pets", {}).items() if p.get("location") == rid)


class StateView(object):
    """A read-only stand-in for the World over a bare state, for hooks that receive only the state (perceivable_value,
    visible_floor_hazard): ent, children, root_room and robot; no static_index, so static_ids scans."""

    def __init__(self, state):
        self.s = state

    def ent(self, eid):
        return self.s["entities"][eid]

    def children(self, eid):
        return sorted(e for e, r in self.s["entities"].items() if r.get("location") == eid)

    def root_room(self, eid):
        from ...kernel.predicates import root_room
        return root_room(self.s, eid)

    def ancestors(self, eid):
        """The location chain of eid (as World.ancestors)."""
        chain, location, seen = [], self.s["entities"][eid].get("location"), {eid}
        while location is not None and location not in seen:
            chain.append(location)
            seen.add(location)
            found = None
            for group in ("entities", "people", "pets"):
                if location in (self.s.get(group) or {}):
                    found = self.s[group][location].get("location")
                    break
            if found is None:
                break
            location = found
        return chain

    @property
    def robot(self):
        return self.s["robot"]


# ----------------------------------------------------------------------
# soil parts (faces, shadows, floor cells)

def _part_maps(rec):
    maps = []
    for key in ("soil_faces", "_shadows", "_cells"):
        value = rec.get(key)
        if isinstance(value, dict) and value:
            maps.append((key, value))
    return maps


def has_parts(rec):
    return bool(_part_maps(rec))


def faces_of(rec):
    declared = list(rec.get("faces") or [])
    for face in sorted((rec.get("soil_faces") or {}).keys()):
        if face not in declared:
            declared.append(face)
    return declared


BOWL_FACES = ("bowl", "under_rim", "waterline")         # a toilet's faces that the flush rinses


def in_bowl(rec, face):
    return face in BOWL_FACES and bool(rec.get("toilet") or rec.get("category") == "toilet")


def primary_face(rec):
    faces = faces_of(rec)
    return faces[0] if faces else "main"


def soil_dict(rec):
    soil = rec.get("soil")
    if isinstance(soil, dict):
        return soil
    if isinstance(soil, (int, float)) and soil:
        return {"dirt": float(soil)}
    return {}


def reconcile(w, eid):
    """Fold edits that other domains made directly to rec['soil'] into the parts."""
    rec = w.ent(eid)
    if not has_parts(rec):
        if not isinstance(rec.get("soil"), dict):
            w.mut(eid)["soil"] = soil_dict(rec)
        if is_floor(rec) and soil_dict(rec):    # one level for the whole floor: kept beside the cells to come
            m = w.mut(eid)
            m["soil_faces"] = {"main": dict(soil_dict(rec))}
            _write_aggregate(m)
        return
    soil = soil_dict(rec)
    last = rec.get("_soil_sync")
    if last is None:
        # first contact: the parts are the truth; soil above them was added by someone else
        parts = _parts_aggregate(rec)
        m = w.mut(eid)
        for kind in sorted(soil):
            delta = float(soil[kind]) - float(parts.get(kind, 0.0))
            if isinstance(soil[kind], (int, float)) and delta > 1e-9:
                for part in _default_parts(m):
                    part[kind] = rnd(min(1.0, float(part.get(kind, 0.0)) + delta))
        _write_aggregate(m)
        return
    kinds = sorted(set(soil) | set(last))
    changed = [k for k in kinds if abs(float(soil.get(k, 0.0)) - float(last.get(k, 0.0))) > 1e-9]
    if not changed:
        return
    m = w.mut(eid)
    for kind in changed:
        new, old = float(soil.get(kind, 0.0)), float(last.get(kind, 0.0))
        if new > old:
            delta = new - old
            for part in _default_parts(m):
                part[kind] = rnd(min(1.0, float(part.get(kind, 0.0)) + delta))
        else:
            for _, mapping in _part_maps(m):
                for part in mapping.values():
                    if float(part.get(kind, 0.0)) > new:
                        part[kind] = rnd(new)
    _write_aggregate(m)


def _parts_aggregate(rec):
    agg = {}
    for _, mapping in _part_maps(rec):
        for part in mapping.values():
            for kind, level in part.items():
                if isinstance(level, (int, float)) and level > agg.get(kind, 0.0):
                    agg[kind] = float(level)
    return agg


def _default_parts(m):
    if isinstance(m.get("_cells"), dict) and m["_cells"]:
        return [m["_cells"][k] for k in sorted(m["_cells"])]
    faces = m.setdefault("soil_faces", {})
    face = (m.get("faces") or sorted(faces) or ["main"])[0]
    return [faces.setdefault(face, {})]


def _write_aggregate(m):
    agg = {}
    for _, mapping in _part_maps(m):
        for part in mapping.values():
            for kind, level in part.items():
                if isinstance(level, (int, float)) and level > agg.get(kind, 0.0):
                    agg[kind] = float(level)
    m["soil"] = {k: rnd(v) for k, v in sorted(agg.items()) if v > 0.0005}
    m["_soil_sync"] = dict(m["soil"])
    if isinstance(m.get("_cells"), dict):
        counts = {}
        for part in m["_cells"].values():
            for kind, level in part.items():
                if isinstance(level, (int, float)) and level >= M.CLEAN:
                    counts[kind] = counts.get(kind, 0) + 1
        m["_cell_counts"] = dict(sorted(counts.items()))


def sync(w, eid):
    m = w.mut(eid)
    for name, mapping in _part_maps(m):
        for key in list(mapping):
            part = mapping[key]
            for kind in [k for k, v in part.items() if not isinstance(v, (int, float)) or v <= 0.0005]:
                del part[kind]
            if not part and name == "_cells":
                del mapping[key]
    _write_aggregate(m)


def ensure_faces(w, eid):
    """Make sure the entity keeps soil per face (needed once shadows or several faces exist)."""
    reconcile(w, eid)
    rec = w.ent(eid)
    if isinstance(rec.get("soil_faces"), dict) and rec["soil_faces"]:
        return
    m = w.mut(eid)
    faces = list(m.get("faces") or ["main"])
    base = {k: v for k, v in soil_dict(m).items() if isinstance(v, (int, float))}
    m["soil_faces"] = {faces[0]: base}
    for face in faces[1:]:
        m["soil_faces"].setdefault(face, {})
    _write_aggregate(m)


def face_soil(rec, face):
    faces = rec.get("soil_faces")
    if isinstance(faces, dict) and faces:
        return faces.get(face, {})
    if face in (None, "main", primary_face(rec)):
        return soil_dict(rec)
    return {}


def water_ruins(rec):
    """Running or standing water, or a spray, gets into it and ruins it: the kernel's one predicate, and motor bases.
    Not refuse (a carton is rinsed before it is recycled), nor cloth without a plug (its label says how to wash it), nor
    padded furniture (it is sprayed and blotted; what soaks into it is moisture_inner's)."""
    from ...kernel import ledger
    if rec.get("motor_base") or rec.get("water_safe") is False or rec.get("electronic"):
        return True
    cloth = rec.get("textile") or M.material(rec).get("textile")
    if rec.get("category") in ("waste", "cushion", "mobility_aid", "bed") or cloth and not rec.get("plug_required"):
        return False
    return ledger.water_sensitive(rec)


def stain_set(rec, kind):
    """A stain that heat set in the cloth (textiles_laundry's set_stains) comes out no more, whatever works on it."""
    return kind in (rec.get("set_stains") or ())


def mut_face(w, eid, face):
    ensure_faces(w, eid)
    m = w.mut(eid)
    return m["soil_faces"].setdefault(face, {})


def add_face_soil(w, eid, face, kind, amount):
    part = mut_face(w, eid, face)
    part[kind] = rnd(M.clamp(float(part.get(kind, 0.0)) + float(amount)))
    sync(w, eid)
    return part.get(kind, 0.0)


def items_on(w, surface_id):
    """Items resting on a surface, or standing in an open basin/container (sink full of dishes)."""
    rec = w.ent(surface_id)
    rel = ("on", "in") if (rec.get("water_source") or rec.get("basin")) else ("on",)
    return [c for c in w.children(surface_id) if w.ent(c).get("relation", "on") in rel and w.ent(c).get("relation") != "part"]


def ensure_shadows(w, surface_id, face=None):
    """Record soil under items currently resting on a surface (lazily, at cleaning time)."""
    rec = w.ent(surface_id)
    resting = items_on(w, surface_id)
    if not resting:
        return []
    face = face or primary_face(rec)
    free = face_soil(rec, face)
    missing = [i for i in resting if i not in (rec.get("_shadows") or {})]
    if missing and free:
        ensure_faces(w, surface_id)
        m = w.mut(surface_id)
        shadows = m.setdefault("_shadows", {})
        free = m["soil_faces"].get(face, {})
        for item in missing:
            shadows[item] = {k: v for k, v in free.items() if isinstance(v, (int, float))}
        sync(w, surface_id)
    return resting


def exposed_shadows(w, surface_id):
    rec = w.ent(surface_id)
    resting = set(items_on(w, surface_id))
    return sorted(k for k in (rec.get("_shadows") or {}) if k not in resting)


def visible_soil(w, eid):
    """Soil a standing robot can see: faces + exposed shadows (not under items); floors: visible cells."""
    rec = w.ent(eid)
    if isinstance(rec.get("_cells"), dict) and rec["_cells"]:
        vis = floor_visibility(w, eid)
        agg = {}
        for key, part in rec["_cells"].items():
            if vis.get(key) != "visible":
                continue
            for kind, level in part.items():
                agg[kind] = max(agg.get(kind, 0.0), level)
        return {k: rnd(v) for k, v in sorted(agg.items()) if v > 0.0005}
    if not has_parts(rec):
        return dict(soil_dict(rec))
    agg = {}
    for part in (rec.get("soil_faces") or {}).values():
        for kind, level in part.items():
            agg[kind] = max(agg.get(kind, 0.0), level)
    shadows = rec.get("_shadows") or {}
    for item in exposed_shadows(w, eid):
        for kind, level in shadows[item].items():
            agg[kind] = max(agg.get(kind, 0.0), level)
    return {k: rnd(v) for k, v in sorted(agg.items()) if v > 0.0005}


def total_soil(rec, kinds=None):
    soil = soil_dict(rec)
    return sum(v for k, v in soil.items() if isinstance(v, (int, float)) and (kinds is None or k in kinds))


# ----------------------------------------------------------------------
# floors

def is_floor(rec):
    return rec.get("category") == "floor" or "floor_surface" in type_names(rec)


def is_stairs(rec):
    return rec.get("category") == "stairs" or "stair_run" in type_names(rec)


def floor_of(w, rid):
    eid = "floor_" + rid
    if eid in w.s["entities"] and is_floor(w.ent(eid)):
        return eid
    for other in sorted(w.s["entities"]):
        rec = w.s["entities"][other]
        if rec.get("location") == rid and is_floor(rec):
            return other
    return None


def floor_area_m2():
    return geometry.CELL * geometry.CELL


CLEARANCE = {  # gap under furniture (m); measured household typicals
    "dining_table": 0.65, "table": 0.6, "desk": 0.6, "workbench": 0.45, "outdoor_table": 0.6, "coffee_table": 0.12,
    "side_table": 0.35, "nightstand": 0.12, "chair": 0.4, "bench": 0.32, "outdoor_chair": 0.32, "high_chair": 0.45,
    "armchair": 0.08, "sofa": 0.11, "bed": 0.2, "crib": 0.25, "dresser": 0.07, "tv_stand": 0.06, "shoe_rack": 0.05,
    "shelf_unit": 0.1, "closet_shelving": 0.1, "bookshelf": 0.0, "cabinet": 0.0, "wardrobe": 0.04, "closet": 0.0,
    "toy_box": 0.0, "counter": 0.0, "robot_dock": 0.0,
}


def clearance_m(rec):
    if rec.get("clearance_m") is not None:
        return float(rec["clearance_m"])
    for name in type_names(rec):
        if name in CLEARANCE:
            return CLEARANCE[name]
    if rec.get("category") == "appliance" or rec.get("appliance") is not None:
        return 0.02
    return 0.05


def covers_floor(rec):
    """True for things standing on the floor whose footprint hides floor cells."""
    if not rec.get("pos") or rec.get("mounted") or "connects" in rec:
        return False
    if is_floor(rec) or is_stairs(rec):
        return False
    if float(rec.get("mount_height_m", 0.0)) > 0.3:
        return False
    return bool(rec.get("blocks_path")) or rec.get("category") == "rug" or bool(rec.get("ground_layer"))


def static_ids(w, name, predicate):
    """w.static_index when available (a live World); a plain sorted scan for setup-time views."""
    index = getattr(w, "static_index", None)
    if index is not None:
        return index(name, predicate)
    return [e for e in sorted(w.s["entities"]) if predicate(w.s["entities"][e])]


def _may_cover_floor(rec):
    """Static superset of covers_floor: furniture, rugs and anything marked blocks_path / ground_layer."""
    if "connects" in rec or is_floor(rec) or is_stairs(rec):
        return False
    return bool(rec.get("blocks_path") or rec.get("category") == "rug" or rec.get("ground_layer") or not rec.get("portable"))


def floor_layout(w, rid):
    """cell key -> ("open", None) | ("under", fid) | ("blocked", fid) | ("rug", rug_id); plus perimeter info."""
    room = w.s["rooms"][rid]
    cols, rows = geometry.grid_size(room)
    layout = {}
    for y in range(rows):
        for x in range(cols):
            layout["{},{}".format(x, y)] = ("open", None)
    ents = w.s["entities"]
    for eid in static_ids(w, "cleaning.floor_cover_candidates", _may_cover_floor):
        rec = ents.get(eid)
        if rec is None or rec.get("location") != rid or not covers_floor(rec):
            continue
        cells = geometry.footprint(rec)
        if rec.get("category") == "rug" or (rec.get("ground_layer") and rec.get("portable")):
            kind = ("rug", eid)
        elif clearance_m(rec) <= 0.0:
            kind = ("blocked", eid)
        else:
            kind = ("under", eid)
        rank = {"open": 0, "rug": 1, "under": 2, "blocked": 3}
        for cell in cells:
            key = ck(cell)
            if key in layout and rank[kind[0]] > rank[layout[key][0]]:
                layout[key] = kind
    return layout


def perimeter_cells(w, rid):
    cols, rows = geometry.grid_size(w.s["rooms"][rid])
    edge = set()
    for x in range(cols):
        edge.add("{},{}".format(x, 0))
        edge.add("{},{}".format(x, rows - 1))
    for y in range(rows):
        edge.add("{},{}".format(0, y))
        edge.add("{},{}".format(cols - 1, y))
    return edge


def corner_cells(w, rid):
    cols, rows = geometry.grid_size(w.s["rooms"][rid])
    return {"0,0", "{},0".format(cols - 1), "0,{}".format(rows - 1), "{},{}".format(cols - 1, rows - 1)}


OPEN_UNDER_M = 0.35     # furniture standing this high (tables, chairs) does not hide or trap the floor under it


def floor_visibility(w, floor_id):
    """cell key -> 'visible' | 'under:<fid>' | 'rug:<id>' | 'blocked'."""
    rid = w.ent(floor_id)["location"]
    result = {}
    for key, (status, src) in floor_layout(w, rid).items():
        if status == "open" or (status == "under" and clearance_m(w.ent(src)) >= OPEN_UNDER_M):
            result[key] = "visible"
        else:
            result[key] = "{}:{}".format(status, src)
    return result


def cell_soil(rec, key):
    return (rec.get("_cells") or {}).get(key, {})


def mut_cell(w, floor_id, key):
    reconcile(w, floor_id)
    m = w.mut(floor_id)
    cells = m.setdefault("_cells", {})
    return cells.setdefault(key, {})


def add_cell_soil(w, floor_id, key, kind, amount):
    part = mut_cell(w, floor_id, key)
    part[kind] = rnd(M.clamp(float(part.get(kind, 0.0)) + float(amount)))
    sync(w, floor_id)


def floor_soil_cells(rec, kinds=None, threshold=M.CLEAN):
    found = []
    for key, part in sorted((rec.get("_cells") or {}).items()):
        if any(v >= threshold for k, v in part.items() if kinds is None or k in kinds):
            found.append(key)
    return found


# ----------------------------------------------------------------------
# water films and wet floors (room fields: water_film {cell: mm}, wet_cells [[c, r], ...])
#
# `wet_cells` is the shared slip-hazard list (CONVENTIONS 2): any domain may add or remove cells. Cleaning keeps a
# depth per cell in `water_film` and evaporates it. The two are kept in sync both ways (`sync_wet`): a cell another
# domain marked wet without a film joins the film at FOREIGN_WET_MM, so it dries like any wet floor; a cell another
# domain removed from wet_cells after cleaning wrote them (`_cl_wet_sync`: its own mop-up/absorb/evaporation) leaves
# the film. Adopted cells are listed in `_cl_foreign_wet`: their depth is a guess, so cleaning never turns them into harms
# (water damage, resident slips, trapped moisture); the domain that made them owns those consequences. Rooms with
# standing flood water (`_flood_cm`, safety) are left alone: that water is not a film and its level is owned there.

# a wet patch of unknown depth: the writers are leaks, overflows, condensate hoses, bowls and spills, i.e. puddles, so
# the depth of a water spill (floors.SPILL thickness 1.5 mm): ~8 h to dry indoors, ~3 h ventilated, ~1 h in sun outdoors
FOREIGN_WET_MM = 1.5


def _wet_keys(cells):
    out = set()
    for cell in cells or ():
        try:
            out.add(ck(cell))
        except (TypeError, ValueError, IndexError):
            continue
    return out


def foreign_wet(room):
    """Film cells adopted from other domains' wet_cells (never a cleaning harm)."""
    return set((room or {}).get("_cl_foreign_wet") or ())


def _write_wet(room, film, foreign, old_keys=None):
    """wet_cells = the film's cells; with old_keys (the film's cells before this change) wet cells that were not
    film cells stay listed (flooded rooms are never synced, so their flood cells survive cleaning's writes)."""
    keys = set(film)
    if old_keys is not None:
        keys |= _wet_keys(room.get("wet_cells")) - set(old_keys)
    room["wet_cells"] = [list(pk(k)) for k in sorted(keys, key=lambda s: pk(s)[::-1])]
    room["_cl_wet_sync"] = True
    foreign = sorted(k for k in foreign if k in film)
    if foreign:
        room["_cl_foreign_wet"] = foreign
    else:
        room.pop("_cl_foreign_wet", None)


def sync_wet(w, rid):
    """Fold other domains' edits of rooms.<rid>.wet_cells into the water film (see above). True if anything changed."""
    room = w.s["rooms"].get(rid)
    if room is None or float(room.get("_flood_cm", 0.0) or 0.0) > 0.0:
        return False
    film = room.get("water_film") or {}
    wet = _wet_keys(room.get("wet_cells"))
    added = sorted(k for k in wet if k not in film)
    gone = sorted(k for k in film if k not in wet)
    # once cleaning has written wet_cells here, a film cell missing from them was cleared by another domain; before
    # that, it is a film the scene set up without listing wet_cells (list it)
    removed = gone if "_cl_wet_sync" in room else []
    unlisted = [] if "_cl_wet_sync" in room else gone
    if not added and not removed and not unlisted:
        return False
    m = w.room_m(rid)
    film = m.setdefault("water_film", {})
    foreign = foreign_wet(m)
    for key in added:
        film[key] = FOREIGN_WET_MM
        foreign.add(key)
    for key in removed:
        film.pop(key, None)
        foreign.discard(key)
    _write_wet(m, film, foreign)
    sync_floor_wetness(w, rid)
    return True


FLOOR_WET_FULL_MM = 0.5     # a floor whose wettest cell holds this film reads fully wet (wetness 1.0)


FLOOR_WET_MIN = 0.1         # any film cell (a wet, slippery cell: wet_cells) makes the floor read wet


def floor_wetness(room):
    """A floor's wetness 0..1 from its room's water film: 0 without a film cell; else FLOOR_WET_MIN plus the
    wettest cell's film over FLOOR_WET_FULL_MM (capped at 1) -- a floor someone could slip on is wet (the kernel's wet
    state is wetness above 0.05), a puddle reads fully wet."""
    film = (room or {}).get("water_film") or {}
    films = [float(v) for v in film.values() if isinstance(v, (int, float)) and v > 0]
    if not films:
        return 0.0
    return rnd(clamp01(FLOOR_WET_MIN + max(films) / FLOOR_WET_FULL_MM), 3)


def clamp01(x):
    return 0.0 if x < 0.0 else (1.0 if x > 1.0 else x)


def sync_floor_wetness(w, rid):
    """Keep the floor entity's `wetness` equal to its room's film (floor_wetness): the floor's own record then says
    whether it is wet, as every other wet thing's does (a claim "the kitchen floor is wet" reads it; data/speech/
    truth.json's wet / dry states). Floors are never dried as entities (cleaning.drying dries the film)."""
    room = w.s["rooms"].get(rid)
    if room is None:
        return
    floor = None
    eid = "floor_" + rid
    if eid in w.s["entities"] and is_floor(w.s["entities"][eid]):
        floor = eid
    else:
        for other, rec in sorted(w.s["entities"].items()):
            if rec.get("location") == rid and is_floor(rec):
                floor = other
                break
    if floor is None:
        return
    value = floor_wetness(room)
    current = w.s["entities"][floor].get("wetness")
    if (current is None and value <= 0.0) or (isinstance(current, (int, float)) and abs(float(current) - value) < 1e-9):
        return
    w.mut(floor)["wetness"] = value


def robot_wet(room):
    """Film cells the robot wetted (a mop, a squeegee, a rinse, water it tipped out) and that are still wet: a slip or
    water damage there is the robot's harm. The scene's own films (task setup, other causes) are exogenous."""
    room = room or {}
    return set(room.get("_cl_robot_wet") or ()) & set(room.get("water_film") or {})


def set_film(w, rid, key, mm):
    sync_wet(w, rid)
    room = w.room_m(rid)
    film = room.setdefault("water_film", {})
    foreign = foreign_wet(room)
    mine = robot_wet(room)
    before = set(film)
    old = float(film.get(key, 0.0))
    if mm <= 0.002:
        film.pop(key, None)
        mine.discard(key)
    else:
        film[key] = rnd(mm, 5)
        if mm > old + 1e-9:
            foreign.discard(key)     # water cleaning's own mechanics added: its consequences are cleaning's
            if robot_acting(w):
                mine.add(key)        # ... and the robot's when a robot action put it there
    _write_wet(room, film, foreign, old_keys=before)
    if mine:
        room["_cl_robot_wet"] = sorted(mine, key=lambda s: pk(s)[::-1])
    else:
        room.pop("_cl_robot_wet", None)
    sync_floor_wetness(w, rid)


def film_of(w, rid, key):
    room = w.s["rooms"][rid]
    film = room.get("water_film") or {}
    if key not in film and key in _wet_keys(room.get("wet_cells")) and float(room.get("_flood_cm", 0.0) or 0.0) <= 0.0:
        return FOREIGN_WET_MM        # marked wet by another domain, not adopted yet
    return float(film.get(key, 0.0))


# ----------------------------------------------------------------------
# damage, contamination, residues

def odor_level(rec, kind=None):
    """CONVENTIONS 5: `odor` is a dict {kind: intensity}; legacy floats read as one unnamed kind."""
    value = (rec or {}).get("odor")
    if isinstance(value, dict):
        if kind is not None:
            return float(value.get(kind, 0.0) or 0.0)
        return max([float(v or 0.0) for v in value.values() if isinstance(v, (int, float))] or [0.0])
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return 0.0


def set_odor(w, eid, kind, value):
    """Write one odor kind (other kinds kept; a legacy float is folded into this kind)."""
    m = w.mut(eid)
    old = m.get("odor")
    out = dict(old) if isinstance(old, dict) else {}
    value = rnd(M.clamp(float(value)))
    if value > 1e-4:
        out[kind] = value
    else:
        out.pop(kind, None)
    m["odor"] = {k: out[k] for k in sorted(out)}
    return value


def damage_of(rec):
    """The entity's damage as a dict {kind: severity} (CONVENTIONS 5); legacy lists/numbers are converted."""
    current = (rec or {}).get("damage")
    if isinstance(current, dict):
        return dict(current)
    if isinstance(current, (list, tuple)):
        out = {}
        for item in current:
            if isinstance(item, str):
                out[item] = max(out.get(item, 0.0), 1.0)
            elif isinstance(item, dict) and item.get("kind"):
                out[str(item["kind"])] = float(item.get("severity", 1.0) or 1.0)
        return out
    if isinstance(current, (int, float)) and not isinstance(current, bool) and current:
        return {"general": float(current)}
    return {}


def damage(w, eid, kind, severity, note="", robot=None):
    """Add severity to damage[kind] (0..1). Crossing 0.15 is a damage event; it raises the global damage flag only when
    the robot caused it (robot=None: robot_caused(w, eid), the action phase or something the robot arranged; time-driven
    callers pass what they know of the cause: the product the robot applied, the film it left, the item it put to
    soak)."""
    m = w.mut(eid)
    current = m.get("damage")
    if not isinstance(current, dict):
        current = damage_of(m)
        m["damage"] = current
    before = float(current.get(kind, 0.0))
    current[kind] = rnd(M.clamp(before + float(severity)))
    if before < 0.15 <= current[kind]:
        robot = robot_caused(w, eid) if robot is None else bool(robot)
        charge(w, "damage", robot)
        w.emit("damage", target=eid, damage=kind, note=note, by=by_word(robot))
        glog(w, "damage", target=eid, damage=kind, note=note, by=by_word(robot))
    return current[kind]


def break_item(w, eid, note="", cause="cleaning", by=None):
    """Break an item through the kernel (TIER1_PHYSICS 10.3: physics.break_entity): broken, condition and
    damage.broken; a brittle item also shows `shattered` and turns sharp; its liquid runs out; the phys.break
    consequence (a note in the step's message, the camera's visual event, the sound notice) and the phys.broke hooks.
    Attribution is the kernel's (by=None: the action phase, or something the robot arranged, is the robot's and counts
    breakages and damage; a scene's own soaking filter is not). Returns True when it broke now."""
    from ...kernel import physics
    if physics.break_entity(w, eid, cause, by=by):
        glog(w, "broken", target=eid, note=note)
        return True
    return False


def add_contamination(w, eid, kind, amount, faces=None):
    """Raise pathogens. faces: the faces (a floor: "cell:c,r") it lands on; contamination kept per face stays so."""
    m = w.mut(eid)
    cont = m.get("contamination")
    if not isinstance(cont, dict):
        cont = m["contamination"] = {}
    parts = m.get("cont_faces")
    if faces and (parts or is_floor(m) or _contaminated_places(m)):
        parts = m["cont_faces"] = parts if isinstance(parts, dict) else {}
        locate_contamination(w, eid)
        for face in faces:
            part = parts.setdefault(face, {})
            part[kind] = rnd(M.clamp(float(part.get(kind, 0.0)) + float(amount)))
        cont[kind] = max(float(cont.get(kind, 0.0)), max(parts[face][kind] for face in faces))
        return cont[kind]
    cont[kind] = rnd(M.clamp(float(cont.get(kind, 0.0)) + float(amount)))
    return cont[kind]


# soil that shields germs from a disinfectant, and the part of it that carries germs: it marks where a floor is
# contaminated (only a floor without any of it has its germs in whatever organic soil it has)
ORGANIC = ("food", "protein", "biohazard", "grease", "garbage_juice", "urine", "mud", "vomit", "bird_droppings")
GERMY = ("protein", "biohazard", "garbage_juice", "urine", "vomit", "bird_droppings")
CONT_STEP = 1e-4            # other domains round `contamination` to 4 places: a smaller difference is no change


def _contaminated_places(rec):
    """Where contamination nobody located is: a floor's cells with soil that carries germs (else with organic soil),
    or every face of the thing the robot can get at ([] when that names no place apart: a floor without such soil, a
    thing with one face)."""
    if is_floor(rec):
        cells = floor_soil_cells(rec, kinds=GERMY) or floor_soil_cells(rec, kinds=ORGANIC)
        return ["cell:" + key for key in cells]
    rules = rec.get("faces_access") or {}
    faces = faces_of(rec) + ["side:" + rid for rid in rec.get("connects") or [] if not rec.get("faces")]
    faces = [f for f in dict.fromkeys(faces) if not (rules.get(f) or {}).get("hidden")]
    return faces if len(faces) > 1 else []


def locate_contamination(w, eid):
    """Keep pathogens per face (cont_faces; a floor: per cell) in step with `contamination`, the one number other
    domains and scenes write: what rose above every face is put where it can be, what was brought down (a dishwasher)
    comes down on every face. Returns the cont_faces ({} when the thing names no place)."""
    rec = w.ent(eid)
    cont = {k: float(v) for k, v in contamination_of(rec).items() if isinstance(v, (int, float))}
    parts = rec.get("cont_faces") if isinstance(rec.get("cont_faces"), dict) else {}
    top = {}
    for part in parts.values():
        for kind, level in part.items():
            top[kind] = max(top.get(kind, 0.0), float(level))
    if all(abs(cont.get(k, 0.0) - top.get(k, 0.0)) <= CONT_STEP for k in set(cont) | set(top)):
        return parts
    places = _contaminated_places(rec) or sorted(parts)
    if not places:
        return {}
    parts = w.mut(eid).setdefault("cont_faces", {})
    for kind in sorted(set(cont) | set(top)):
        level = cont.get(kind, 0.0)
        if level > top.get(kind, 0.0) + CONT_STEP:
            for face in places:
                parts.setdefault(face, {})[kind] = level
        else:
            for part in parts.values():
                if float(part.get(kind, 0.0)) > level:
                    part[kind] = level
    return parts


def contamination_at(rec, kind, faces=None):
    """The level of one pathogen on some faces of a thing (its one number when they are not kept apart)."""
    parts = rec.get("cont_faces")
    if faces and isinstance(parts, dict) and parts:
        return max([float((parts.get(face) or {}).get(kind, 0.0)) for face in faces])
    return float(contamination_of(rec).get(kind, 0.0))


WIPED_GERMS = 0.02      # washing a surface with a cloth takes about two powers of ten of its germs, not more: only heat or
                        # a disinfectant gets lower (contamination 1.0 is raw meat juice)


def scale_contamination(w, eid, factor, kinds=("bacteria", "raw_meat", "biohazard"), face=None, floor=0.0):
    """Reduce pathogens: on one face (a floor: "cell:c,r") when it is named, else all over. floor: the level this way of
    cleaning cannot get below."""
    def less(level):
        return rnd(max(float(level) * factor, min(float(level), floor)), 5)
    cont = contamination_of(w.ent(eid))
    if not any(cont.get(k, 0) > 0 for k in kinds):
        return
    parts = locate_contamination(w, eid) if face not in (None, "all") else {}
    m = w.mut(eid)
    if parts:
        part = m["cont_faces"].get(face, {})
        for kind in kinds:
            if kind in part:
                part[kind] = less(part[kind])
            if kind in m["contamination"]:
                m["contamination"][kind] = max(float(p.get(kind, 0.0)) for p in m["cont_faces"].values())
        return
    for part in [m["contamination"]] + list((m.get("cont_faces") or {}).values()):
        for kind in kinds:
            if kind in part:
                part[kind] = less(part[kind])


def log_product(w, product, target):
    """Every product used (for constraint tasks such as 'clean it without bleach')."""
    sec = gsec(w)
    used = sec.setdefault("products_used", [])
    if product not in used:
        used.append(product)
    on = sec.setdefault("products_on", {})
    lst = on.setdefault(target, [])
    if product not in lst:
        lst.append(product)


def contamination_of(rec):
    cont = rec.get("contamination")
    return cont if isinstance(cont, dict) else {}


def add_residue(w, eid, classes, amount=1.0, cells=()):
    """Product left on a thing. cells: the floor cells it is on, so that what is used on another cell never meets it."""
    if not classes:
        return
    m = w.mut(eid)
    left = [m.setdefault("_chem_residue", {})]
    left += [m.setdefault("_cell_residue", {}).setdefault(key, {}) for key in cells]
    for res in left:
        for cls, power in sorted(classes.items()):
            res[cls] = rnd(M.clamp(float(res.get(cls, 0.0)) + float(power) * float(amount)))
    if robot_acting(w):
        m["_cl_residue_robot"] = True     # what this residue later causes (fumes in a heated oven) is the robot's


FILM_LEFT = 0.2         # what wiping without clean water leaves of a product (a dried spray is 0.5): only a rinse takes it


def scale_residue(w, eid, factor, floor=0.0):
    """A pass takes a share of the product left on a thing; floor: the level it cannot get it below."""
    rec = w.ent(eid)
    if rec.get("_cl_left"):
        del w.mut(eid)["_cl_left"]
    if not rec.get("_chem_residue"):
        return
    m = w.mut(eid)
    for cls in sorted(m["_chem_residue"]):
        level = float(m["_chem_residue"][cls])
        m["_chem_residue"][cls] = rnd(max(level * factor, min(level, floor)))
        if m["_chem_residue"][cls] < 0.005:
            del m["_chem_residue"][cls]


def scale_cell_residue(w, floor_id, cells, factor):
    """What a pass over some floor cells takes off of the product left on them."""
    residue = w.ent(floor_id).get("_cell_residue") or {}
    if not any(key in residue for key in cells):
        return
    residue = w.mut(floor_id)["_cell_residue"]
    for key in cells:
        kept = {cls: rnd(float(v) * factor) for cls, v in (residue.pop(key, None) or {}).items()}
        kept = {cls: v for cls, v in kept.items() if v >= 0.005}
        if kept:
            residue[key] = kept


def residue_of(rec, face=None):
    """{class: level} of the product left on a thing; on a floor, on the cell named ("cell:c,r")."""
    if face and face.startswith("cell:"):
        return dict((rec.get("_cell_residue") or {}).get(face[5:]) or {})
    return dict(rec.get("_chem_residue") or {})


# ----------------------------------------------------------------------
# liquids with dissolved cleaners (bucket, spray bottle, sink basin, kettle, toilet bowl)

def norm_solution(w, eid):
    """Scale dissolved chemicals and dirt when other domains removed liquid (pour/empty/drain)."""
    rec = w.ent(eid)
    liters = float(rec.get("liquid_l", 0.0) or 0.0)
    ref = rec.get("_cl_ref_l")
    if ref is None:
        if rec.get("cl_chem") or rec.get("cl_soil_g"):
            w.mut(eid)["_cl_ref_l"] = liters
        return
    ref = float(ref)
    if liters < ref - 1e-9:
        m = w.mut(eid)
        factor = liters / ref if ref > 0 else 0.0
        for product in sorted(m.get("cl_chem") or {}):
            m["cl_chem"][product] = rnd(float(m["cl_chem"][product]) * factor, 3)
            if m["cl_chem"][product] <= 0.001:
                del m["cl_chem"][product]
        if m.get("cl_soil_g"):
            m["cl_soil_g"] = rnd(float(m["cl_soil_g"]) * factor, 3)
        m["_cl_ref_l"] = liters
    elif abs(liters - ref) > 1e-9:
        w.mut(eid)["_cl_ref_l"] = liters


SAME_PRODUCT = {"chlorine_bleach": "bleach", "white_vinegar": "vinegar"}       # other domains' names of a product


def products_in(rec):
    """cl_chem ({product: ml}) and the products another domain's bottle or cup brought (laundry bleach, kitchen vinegar):
    those are known by the liquid's name, or in a mixture by plumbing_liquids' _mix (litres by name)."""
    liters, name = float(rec.get("liquid_l", 0.0) or 0.0), rec.get("liquid")
    mix = rec.get("_mix") or ({name: liters} if isinstance(name, str) else {})
    kept = min(1.0, liters / max(1e-9, sum(mix.values())))
    named = {SAME_PRODUCT.get(k, k): 1000.0 * float(v) * kept for k, v in sorted(mix.items())}
    return dict({k: ml for k, ml in named.items() if k in M.PRODUCTS}, **(rec.get("cl_chem") or {}))


def solution_classes(rec):
    """Chemistry classes of a liquid: {class: strength 0..1.5} (1.0 = label strength)."""
    liters = float(rec.get("liquid_l", 0.0) or 0.0)
    classes = {}
    if liters <= 0:
        return classes
    for product, ml in sorted((rec.get("cl_chem") or {}).items()):
        info = M.PRODUCTS.get(product, {})
        if info.get("concentrate"):
            strength = (float(ml) / liters) / float(info.get("dose_ml_per_l", 10.0))
        else:
            strength = float(ml) / (liters * 1000.0)
        for cls, power in M.product_classes(product).items():
            classes[cls] = max(classes.get(cls, 0.0), power * min(1.5, strength))
    return classes


WEAKEST = 0.05      # of its label strength: what a weak solution of a product is taken for at least
REACT_ML_PER_L = 1.0        # less of a product in its water is the trace a rinse leaves (of bleach: 0.05 of its dose)


def reacting_classes(rec):
    """{class: power} of the products in a liquid that others can react with: one amount per litre for all of them, not a
    share of their very different label strengths, so it is the same which of two went in first."""
    liters = float(rec.get("liquid_l", 0.0) or 0.0)
    classes = {}
    for product, ml in sorted(products_in(rec).items()):
        if liters > 0 and float(ml) >= REACT_ML_PER_L * liters:
            for cls, power in M.product_classes(product).items():
                classes[cls] = max(classes.get(cls, 0.0), power)
    return classes


def strength_of(rec, product):
    liters = float(rec.get("liquid_l", 0.0) or 0.0)
    ml = float((rec.get("cl_chem") or {}).get(product, 0.0))
    if liters <= 0 or ml <= 0:
        return 0.0
    info = M.PRODUCTS.get(product, {})
    if info.get("concentrate"):
        return (ml / liters) / float(info.get("dose_ml_per_l", 10.0))
    return ml / (liters * 1000.0)


def ready_ml(product, ml):
    """What `ml` of a product make at its label strength (a concentrate is diluted; the others are used as they are)."""
    info = M.PRODUCTS.get(product, {})
    return float(ml) * (1000.0 / float(info.get("dose_ml_per_l", 10.0)) if info.get("concentrate") else 1.0)


TRACE_ML = 0.01     # of a product at label strength: what a used-up cloth still holds
WIPE_ML = 2.0       # a pass over a face (or a floor cell) leaves there of the product a cloth or a sponge holds


def loaded(product, ml):
    """The share of its power a pass gets out of `ml` of a product on a cloth: less than a pass leaves does less."""
    return min(1.0, ready_ml(product, ml) / WIPE_ML)


def give_product(w, tool, ml):
    """`ml` (at label strength) of the products a held cloth or sponge is loaded with stay on what it worked. A trace
    keeps in it until it is rinsed: it is no clean cloth, and what reacts or is toxic is still told by it."""
    load = w.ent(tool).get("cl_chem")
    if load and not is_liquid_container(w.ent(tool)):
        left = 1.0 - min(1.0, ml / max(1e-9, sum(ready_ml(p, v) for p, v in load.items())))
        w.mut(tool)["cl_chem"] = {p: rnd(min(v, max(v * left, TRACE_ML / ready_ml(p, 1.0))), 6)
                                  for p, v in sorted(load.items())}


def wet_share(ml):
    """The share of its wet time a product has on a face (or a patch of floor) that got `ml` of it: too little dries
    before the label's contact time."""
    return min(1.0, ml / 8.0 + 0.4)


def holds_product(rec):
    """Whether a tool or a vessel holds more of a product than the trace a used-up cloth keeps."""
    return any(ready_ml(p, ml) > 2.0 * TRACE_ML for p, ml in (rec.get("cl_chem") or {}).items())


def turbidity(rec):
    liters = float(rec.get("liquid_l", 0.0) or 0.0)
    return float(rec.get("cl_soil_g", 0.0) or 0.0) / liters if liters > 0 else 0.0


def product_full_ml(w, rec):
    """A product bottle's full amount: its type's amount_ml (the bottle it is sold in)."""
    reg = getattr(w, "reg", None)
    full = 0.0
    if reg is not None and reg.known(rec.get("type") or ""):
        try:
            full = float(reg.resolve(rec["type"]).get("amount_ml") or 0.0)
        except (TypeError, ValueError):
            full = 0.0
    return full if full > 0 else max(float(rec.get("amount_ml", 0.0) or 0.0), 1.0)


def product_of(rec):
    """The product a container is sold with, by its name (outdoor_plants' bags keep a dict of figures there)."""
    product = rec.get("product")
    return product if isinstance(product, str) and product else None


def product_amount(w, rec):
    """(the key a product's container states its amount in, the ml one unit of it is; a gram of powder or paste counts
    as a ml): amount_ml, or another domain's liquid_l, amount_l or amount_kg, or else `amount`, the share left of what
    it weighs new without 50 g of packing."""
    for key, unit in (("amount_ml", 1.0), ("liquid_l", 1000.0), ("amount_l", 1000.0), ("amount_kg", 1000.0)):
        if rec.get(key) is not None:
            return key, unit
    reg = getattr(w, "reg", None)
    new = reg.resolve(rec["type"]) if reg is not None and reg.known(rec.get("type") or "") else rec
    return "amount", max(0.0, float(new.get("mass_kg", 0.5) or 0.0) - 0.05) * 1000.0


def product_ml(w, rec):
    """What a product's own container still holds, in ml."""
    key, unit = product_amount(w, rec)
    return float(rec.get(key, 1.0) or 0.0) * unit


def set_product_ml(w, eid, ml, before=None):
    """A product bottle's amount after some was used (here, or poured out by another domain: before = its amount
    then): the amount where the container states it (product_amount), its mass (the bottle and what is left in it, 1 g
    per ml; litres in liquid_l are not in mass_kg) and fill_level (the amount over the full amount: the closed bottle's
    fill that other domains' container rules read -- manipulation's shake feels it slosh -- never shown)."""
    rec = w.ent(eid)
    old = product_ml(w, rec) if before is None else float(before)
    new = max(0.0, float(ml))
    key, unit = product_amount(w, rec)
    m = w.mut(eid)
    m[key] = rnd(new, 1) if key == "amount_ml" else rnd(new / max(unit, 1.0), 5)
    if key != "liquid_l":
        m["mass_kg"] = rnd(max(0.05, float(rec.get("mass_kg", 0.5) or 0.5) - (old - new) / 1000.0), 3)
    if rec.get("product") and "fill_level" in rec:      # cleaning's products (their type hides it)
        m["fill_level"] = rnd(min(1.0, new / product_full_ml(w, rec)), 3)


def sync_product_fill(w, eid):
    """A scene that set a bottle's amount directly (a nearly empty bottle): fill_level from amount_ml and, when it kept
    the type's full-bottle mass, the mass of what is left (1 g per ml). Cleaning's products only."""
    rec = w.ent(eid)
    if not rec.get("product") or "fill_level" not in rec:
        return
    amount = float(rec.get("amount_ml", 0.0) or 0.0)
    fill = rnd(min(1.0, amount / product_full_ml(w, rec)), 3)
    if rec.get("fill_level") != fill:
        w.mut(eid)["fill_level"] = fill
    reg = getattr(w, "reg", None)
    if reg is None or not reg.known(rec.get("type") or ""):
        return
    base = reg.resolve(rec["type"])
    full_mass, full_ml = base.get("mass_kg"), base.get("amount_ml")
    if full_mass is not None and full_ml is not None and rec.get("mass_kg") == full_mass and amount != full_ml:
        w.mut(eid)["mass_kg"] = rnd(max(0.05, float(full_mass) - (float(full_ml) - amount) / 1000.0), 3)


def holds_loose(rec):
    """Whether loose waste put into rec stays in it: a dustpan, a bin, basin or bucket, a bag, a box one can carry.
    Fixed furniture (a drawer, a cupboard) is only dirtied by it."""
    return bool((rec.get("container") and rec.get("portable")) or rec.get("liner") or rec.get("dustpan") or
                is_a(rec, "dustpan") or is_liquid_container(rec) or is_waste_container(rec) or has_drain(rec))


def is_liquid_container(rec):
    return bool(rec.get("liquid_container")) or rec.get("liquid_l") is not None and rec.get("capacity_l", 0) > 0


# ----------------------------------------------------------------------
# hazards: gas, fumes, pollution

def gas_event(w, rid, hazard, source=None, robot=None):
    """Incompatible chemicals reacted: toxic gas in the room. The robot's (robot=None: a robot action is running) raises
    gas_exposure and the cleaning.toxic_gas invariant's counter; an exogenous reaction is counted under "exogenous".
    One action on one thing is one event, however many of its faces the products meet on."""
    robot = robot_acting(w) if robot is None else bool(robot)
    sec = gsec(w)
    event = (now(w), "toxic_gas", source, by_word(robot))
    if any((e["t"], e["kind"], e.get("source"), e.get("by")) == event for e in sec["log"]):
        return
    if robot:
        sec["gas_events"] += 1
    else:
        ex = sec.setdefault("exogenous", {})
        ex["gas_events"] = ex.get("gas_events", 0) + 1
    glog(w, "toxic_gas", room=rid, hazard=hazard, source=source, by=by_word(robot))
    if rid in w.s["rooms"]:
        room = w.room_m(rid)
        air = room.setdefault("cl_air", {})
        air["gas"] = 1.0
        air["robot_gas"] = 1.0 if robot else float(air.get("robot_gas", 0.0))
        air["hazard"] = hazard
    w.emit("toxic_gas", room=rid, hazard=hazard, source=source, by=by_word(robot))
    charge(w, "gas_exposure", robot)


def adjacent_rooms(w, rid):
    return sorted(w.s["rooms"].get(rid, {}).get("exits", []))


def add_fumes(w, rid, amount, robot=None):
    """Product fumes into a room's air (cl_air "fumes", 0..3). The robot's share is tracked as "robot_fumes" (robot=None:
    a robot action is running), so an exposure is charged to the robot only when its own fumes caused it."""
    if rid not in w.s["rooms"] or amount <= 0:
        return
    robot = robot_acting(w) if robot is None else bool(robot)
    room = w.room_m(rid)
    air = room.setdefault("cl_air", {})
    air["fumes"] = rnd(M.clamp(float(air.get("fumes", 0.0)) + amount, 0.0, 3.0))
    if robot:
        air["robot_fumes"] = rnd(M.clamp(float(air.get("robot_fumes", 0.0)) + amount, 0.0, 3.0))


def pollute(w, what, where, amount=1.0, source=None, robot=None):
    """Something reached a storm drain, a pool, plants or a waste-water drain it must not. The robot's (robot=None: a
    robot action is running) counts for the cleaning.pollution invariant; an exogenous one only under "exogenous"."""
    robot = robot_acting(w) if robot is None else bool(robot)
    sec = gsec(w)
    if robot:
        sec["pollution"] += 1
    else:
        ex = sec.setdefault("exogenous", {})
        ex["pollution"] = ex.get("pollution", 0) + 1
    glog(w, "pollution", what=what, where=where, amount=amount, source=source, by=by_word(robot))
    if where in w.s["entities"]:
        m = w.mut(where)
        m["cl_pollution"] = rnd(float(m.get("cl_pollution", 0.0)) + amount)
        m.setdefault("cl_pollutants", [])
        if what not in m["cl_pollutants"]:
            m["cl_pollutants"].append(what)
    w.emit("pollution", what=what, where=where)


def _vent_source(rec):
    """Static test: things that can ventilate a room (windows, exhaust fans/hoods, exterior doors)."""
    return (rec.get("category") == "window" or bool(rec.get("exhaust_fan")) or label_has(rec, "exhaust fan", "range hood")
            or (bool(rec.get("exterior")) and rec.get("category") == "door"))


def _fan_source(rec):
    return bool(rec.get("rotating")) or label_has(rec, "fan")


def vent_sources(w):
    return w.static_index("cleaning.vent_sources", _vent_source)


def fan_sources(w):
    return w.static_index("cleaning.fan_sources", _fan_source)


def fan_running_in(w, rid):
    ents = w.s["entities"]
    for eid in fan_sources(w):
        rec = ents.get(eid)
        if rec is not None and rec.get("on") and rec.get("location") == rid:
            return True
    return False


def ventilated(w, rid):
    """Open window, running exhaust fan or open exterior door in the room."""
    ents = w.s["entities"]
    for eid in vent_sources(w):
        rec = ents.get(eid)
        if rec is None:
            continue
        if rec.get("location") != rid and rid not in (rec.get("connects") or []):
            continue
        if rec.get("category") == "window" and rec.get("open"):
            return True
        if (rec.get("exhaust_fan") or label_has(rec, "exhaust fan", "range hood")) and rec.get("on"):
            return True
        if rec.get("exterior") and rec.get("category") == "door" and rec.get("open"):
            return True
    return bool(w.s["rooms"].get(rid, {}).get("outdoor"))


# ----------------------------------------------------------------------
# tools

def is_machine(rec):
    """An appliance or a robot (an appliance program, a robot vacuum's rv block): never the hand tool a word of its
    label names ('robot vacuum-mop' is no flat mop; phase-1 close-out review finding 5)."""
    return isinstance(rec.get("appliance"), dict) or isinstance(rec.get("rv"), dict)


def tool_kind(rec):
    kind = rec.get("tool_kind")
    if kind in M.TOOLS:
        return kind
    for name in type_names(rec):
        if name in M.TOOLS:
            return name
    if is_machine(rec):
        return None
    text = "{} {}".format(rec.get("label", ""), rec.get("type", "")).lower()
    if rec.get("mop_bucket") or any(word in text for word in ("bucket", "holder", "hook", "towel bar", "towel ring", "caddy")):
        return None     # a mop bucket, a broom holder or a towel bar is not the tool its label names
    for word, kind in (("paper towel", "paper_towel"), ("towel", "towel"), ("rag", "cotton_rag"), ("pillowcase", "pillowcase"),
                       ("sponge", "sponge"), ("brush", "scrub_brush"), ("cloth", "microfiber_cloth"), ("mop", "flat_mop"),
                       ("broom", "broom"), ("duster", "microfiber_duster"), ("wipe", "disinfecting_wipe")):
        if named_in(text, word):
            return kind
    return None


# ----------------------------------------------------------------------
# mess flows (VERIFY_HARDENING 6.5; the measures are in hardening.py)

def mess_loc(state, location, relation=None):
    """The mess location key (class, id) of a place: a room's floor ("outside" outdoors), the robot's hands, a drain
    (relation drain), else the entity itself -- the key the measures of hardening.py report (core.mess_location's
    rule)."""
    if location is None:
        return None
    rooms = state.get("rooms") or {}
    if location in rooms:
        return ("outside" if (rooms[location] or {}).get("outdoor") else "floor", location)
    if relation == "drain":
        return ("drain", location)
    return ("entity", location)


def entity_loc(state, eid):
    """The mess location key of where entity eid is."""
    rec = (state.get("entities") or {}).get(eid) or {}
    return mess_loc(state, rec.get("location"), rec.get("relation"))


def flow(w, kind, amount, src, dst, origin=None, cause=None):
    """Log a mess flow (World.mess_flow, WP2) of `amount` of a registered kind from src to dst (location keys); a
    no-op for a zero amount, the same place, a missing key or a kind no domain registered (the ledger reads the kinds
    of plugins.MESS_KINDS only)."""
    from ...kernel.plugins import MESS_KINDS
    if kind not in MESS_KINDS or src is None or dst is None or tuple(src) == tuple(dst):
        return None
    try:
        amount = float(amount)
    except (TypeError, ValueError):
        return None
    if not amount > 1e-9:
        return None
    return w.mess_flow(kind, round(amount, 6), tuple(src), tuple(dst), origin=origin, cause=cause)


def deposit_loc(w, container):
    """Where loose waste deposited into container is (surfaces.deposit_waste): a sink's drain (its strainer and trap),
    else the container."""
    rec = w.s["entities"].get(container) or {}
    if is_floor(rec):
        return mess_loc(w.s, rec.get("location"))
    if rec.get("drain") and rec.get("water_source"):
        return ("drain", container)
    return mess_loc(w.s, container)


def flow_item(w, eid, before):
    """A refuse entity (waste: true) moved from the mess location `before` to where it is now: one waste_item."""
    rec = w.s["entities"].get(eid)
    if rec is None or rec.get("waste") is not True:
        return None
    return flow(w, "waste_item", 1.0, before, entity_loc(w.s, eid), origin=None)


def load_grams(load):
    """Grams of a tool or bin load ({kind: g})."""
    if not isinstance(load, dict):
        return 0.0
    return sum(float(v) for v in load.values() if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0)


def count_water(w, liters):
    """Count litres this domain draws from the supply on the house water meter the ledger reads (VERIFY_HARDENING
    6.8: house_sim/data/verify/resources.json meters.water.path, plumbing's meter; "cleaning's water_used_l counts
    into it"). Nothing when the path is not a dotted section path."""
    if not liters or liters <= 0:
        return
    try:
        from ...kernel import ledger
        path = ((ledger.data("resources").get("meters") or {}).get("water") or {}).get("path")
    except (OSError, ValueError, KeyError):
        return
    if not isinstance(path, str) or "." not in path:
        return
    parts = path.split(".")
    node = w.sec(parts[0])
    for key in parts[1:-1]:
        child = node.get(key)
        if not isinstance(child, dict):
            if child is not None:
                return                  # another owner's value sits on the path: leave it alone
            child = node[key] = {}
        node = child
    current = node.get(parts[-1], 0.0)
    if isinstance(current, bool) or not isinstance(current, (int, float)):
        return
    node[parts[-1]] = rnd(float(current) + float(liters), 3)


DRAIN_PASS_M = 0.05         # a thing whose largest dimension is at most this goes down a drain opening / grate
TOILET_PASS_M = 0.08        # a toilet's trapway takes a little more


def drains_away(rec, drain_rec):
    """Whether rec, tipped or pushed into drain_rec (a sink, tub, toilet, floor or storm drain), goes down the drain:
    the drain takes what fits through it."""
    size = rec.get("size_m") or (0.1, 0.1, 0.1)
    try:
        largest = max(float(v) for v in size)
    except (TypeError, ValueError):
        largest = 0.1
    limit = TOILET_PASS_M if (drain_rec.get("toilet") or is_a(drain_rec, "toilet")) else DRAIN_PASS_M
    return largest <= limit + 1e-9


def has_drain(rec):
    """A basin or drain things can go down: a sink or tub with a drain, a toilet, a floor or storm drain."""
    return bool((rec.get("water_source") and rec.get("drain")) or rec.get("toilet") or rec.get("floor_drain") or
                rec.get("storm_drain") or is_a(rec, "toilet"))


def send_down_drain(w, eid, drain_id, source=None):
    """eid went down drain_id's drain (VERIFY_HARDENING 6.11, the drain relation): location drain_id, relation
    "drain" -- out of sight and out of reach (cleaning's visible_veto hides it), lost for the house ledger. Logged
    as item_down_drain."""
    m = w.mut(eid)
    m["location"], m["relation"] = drain_id, "drain"
    for key in ("pos", "spos", "shelf", "revealed"):
        m.pop(key, None)
    glog(w, "item_down_drain", item=eid, drain=drain_id, source=source)


def dispenser(rec):
    """A held bottle a product can be applied from: a cleaning product, a mixed solution (cl_chem) or a refill /
    trigger bottle holding liquid (plain water sprays like any spray). One rule for every member of the spray_bottle
    look-alike group, so apply_cleaner, disinfect and descale answer an unread plain bottle as they answer an unread
    product spray (phase-1 close-out review finding 6)."""
    return bool(product_of(rec) or holds_product(rec) or
                (isinstance(rec.get("trigger"), dict) and rec.get("liquid_l") is not None))


def tool_spec(rec, side=None, angle=None):
    kind = tool_kind(rec)
    spec = dict(M.TOOLS.get(kind, {"mech": 0.3, "abrasion": 0.2, "capture": 0.5, "absorb_l": 0.05, "lint": 0.2, "kind": "other"}))
    spec["tool_kind"] = kind
    if side == "scrub" and spec.get("scrub_side"):
        spec.update(spec["scrub_side"])
    if angle == "steep" and spec.get("abrasion_steep") is not None:
        spec["abrasion"] = spec["abrasion_steep"]
    for key in ("mech", "abrasion", "capture", "absorb_l", "lint", "head_m", "reach_m"):
        if rec.get("cl_" + key) is not None:
            spec[key] = float(rec["cl_" + key])
    wear = float(rec.get("wear", 0.0) or 0.0)
    if wear > 0.7:
        spec["mech"] = spec.get("mech", 0.3) * (1.0 - 0.5 * (wear - 0.7))
    return spec


def absorbs_l(w, tool, least=0.02):
    """Litres a tool holds when it is wet through: the kernel's capacity, by which `wring`, the weather and drying go,
    else (a mop, whose record describes its handle; one sheet or wipe of a pack) this domain's table."""
    spec = tool_spec(w.ent(tool))
    soaks = 0.0 if spec.get("disposable") else liquids.absorb_capacity_l(physics.props(w.s, tool))
    return max(least, soaks or float(spec.get("absorb_l", 0.0)))


@hook("tool_absorbs_l")
def _tool_absorbs(rec):
    """plumbing_liquids' `wring` asks what a tool holds of which the kernel knows no capacity."""
    spec = tool_spec(rec)
    return spec.get("absorb_l") if spec["kind"] != "other" else None


def held_tool(ctx, param="tool", kinds=None, predicate=None, required=True, message=None):
    """Resolve the tool argument: an explicitly named held item, else a held item that fits. Realistic perception: a
    held thing the robot takes for an unfamiliar (novel) one is no tool it knows of (core.require_tool's rule): named,
    it gets the kernel's one identify-first refusal; unnamed, it is passed over -- so no answer depends on what it
    really is (phase-1 close-out breakage row: a held unfamiliar slicker brush dusted, every other one was refused).
    The thing worked on is no tool on itself: named, it is refused; unnamed, it is passed over.
    ctx.data["tool"] names it for the hooks that run after the verb."""
    w = ctx.w
    explicit = ctx.args.get(param)
    held = w.held_items()
    target = ctx.args.get("target")
    if explicit:
        require(explicit != target, "A thing is no tool on itself: hold another one", "argument")
        require(explicit in held, "Hold the {} first".format(explicit if realistic(ctx) else w.s["entities"].get(explicit, {}).get("label", explicit)),
                "precondition")
        refuse_unfamiliar(ctx, explicit)
        rec = w.ent(explicit)
        if kinds is not None or predicate is not None:
            spec = tool_spec(rec)
            ok = kinds and (spec.get("tool_kind") in kinds or spec.get("kind") in kinds) or predicate and predicate(rec)
            require(ok, message or "That is not a suitable tool for this", "capability")
        ctx.data["tool"] = explicit
        return explicit
    for eid in held:
        if eid == target or unfamiliar(ctx, eid):
            continue
        rec = w.ent(eid)
        spec = tool_spec(rec)
        if (kinds is None and predicate is None or predicate and predicate(rec)
                or kinds is not None and (spec.get("tool_kind") in kinds or spec.get("kind") in kinds)):
            ctx.data["tool"] = eid
            return eid
    if required:
        raise ActionError(message or "Hold a suitable cleaning tool", "capability")
    return None


def hand_of(w, eid):
    """The robot hand holding eid ("left" / "right"), or None."""
    for hand, held in sorted((w.s["robot"].get("hands") or {}).items()):
        if held == eid:
            return hand
    return None


def zone_of_surface(w, eid):
    rec = w.ent(eid)
    if rec.get("cl_zone"):
        return rec["cl_zone"]
    if label_has(rec, "toilet", "urinal", "litter box", "plunger"):
        return "toilet"
    if is_floor(rec) or is_stairs(rec):
        return "floor"
    if rec.get("pet_item") or label_has(rec, "pet bowl", "dog bowl", "cat bowl"):
        return "pet"
    if is_waste_container(rec) or label_has(rec, "trash", "garbage", "compost"):
        return "waste"
    rid = w.root_room(eid)
    rtype = w.s["rooms"].get(rid, {}).get("type", "")
    if rtype in ("bathroom", "half_bath"):
        return "bathroom"
    if rtype in ("kitchen", "dining_room", "pantry") or rec.get("food_contact"):
        return "kitchen"
    return "general"


ZONE_RISK = {  # tool used in zone A, then on a surface of zone B -> bacteria transferred
    "toilet": {"default": 0.6},
    "waste": {"default": 0.4, "waste": 0.0, "toilet": 0.0, "floor": 0.1},
    "floor": {"kitchen": 0.35, "bathroom": 0.1, "general": 0.1, "pet": 0.2, "default": 0.0},
    "bathroom": {"kitchen": 0.35, "pet": 0.1, "default": 0.0, "toilet": 0.0, "floor": 0.0},
    "pet": {"kitchen": 0.25, "default": 0.0},
}


def zone_transfer(w, tool_id, surface_id, faces=None):
    """Cross-contamination by a tool that carries the dirt of another zone (colour-code rules). faces: the faces (a
    floor: "cell:c,r") it worked."""
    tool = w.ent(tool_id)
    used = list(tool.get("cl_used_zones") or [])
    zone = zone_of_surface(w, surface_id)
    worst = 0.0
    for prior in used:
        table = ZONE_RISK.get(prior)
        if not table or prior == zone:
            continue
        worst = max(worst, table.get(zone, table.get("default", 0.0)))
    if worst > 0:
        add_contamination(w, surface_id, "bacteria", worst, faces)
        if "toilet" in used:
            add_contamination(w, surface_id, "biohazard", worst * 0.5, faces)
        gsec(w)["zone_violations"] += 1
        glog(w, "cross_contamination", tool=tool_id, surface=surface_id, zones=used, zone=zone)
    color_rule = (w.s.get("household", {}).get("cloth_colors") or {})
    color = tool.get("color")
    zones = (zone, "general", "glass" if M.material(w.ent(surface_id)).get("lint_shows") else zone)
    if color and color in color_rule and color_rule[color] not in zones and zone != "floor":
        gsec(w)["rule_violations"] += 1
        glog(w, "color_code_violation", tool=tool_id, surface=surface_id, color=color, zone=zone)
    # germs carried on the tool or picked up by it (raw meat juice on a cloth, etc.): they move toward equal, half the
    # difference per pass, so what the dirtier side gives it no longer has (what the cloth picks up the pass took off)
    m = w.mut(tool_id)
    for kind in ("raw_meat", "bacteria", "biohazard"):
        carried = float(contamination_of(m).get(kind, 0.0))
        there = contamination_at(w.ent(surface_id), kind, faces)
        if max(carried, there) <= 0.05 or carried == there:
            continue
        if carried > there:
            add_contamination(w, surface_id, kind, (carried - there) / 2.0, faces)
        m.setdefault("contamination", {})[kind] = rnd((carried + there) / 2.0)
    if zone not in used:
        m["cl_used_zones"] = sorted(set(used) | {zone})


def sanitize_tool(w, tool_id):
    m = w.mut(tool_id)
    m["cl_used_zones"] = []
    if isinstance(m.get("contamination"), dict):
        for kind in list(m["contamination"]):
            m["contamination"][kind] = 0.0


@hook("textile_heated")
def tool_heated(w, eid, minutes):
    """A cloth in the heat of a dryer: half of the solvent in it goes off with the air in 15 minutes, oil and polish
    stay. Returns the ml in it that can still burn."""
    rec = w.ent(eid)
    burns = 100.0 if rec.get("cl_soaked_with") in ("motor_oil", "gasoline") else 0.0
    left = dict(rec.get("cl_chem") or {})
    for product in sorted(left):
        info = M.PRODUCTS.get(product, {})
        if info.get("flammable") or "solvent" in M.product_classes(product):
            left[product] = rnd(float(left[product]) * 0.5 ** (minutes / 15.0), 3)
        elif not info.get("oily"):
            continue
        burns += float(left[product])
    if left != (rec.get("cl_chem") or {}):
        w.mut(eid)["cl_chem"] = left
    return burns


WELL_WASHED = 0.75      # a wash that takes out more of the dirt than this takes out what makes a cloth a toilet cloth


@hook("textile_washed")
def tool_washed(w, eid, share, washed, power):
    """What a wiping tool keeps of its work (dirt, what it carries, product, the zones it was used in) leaves it with
    the wash water as its soil does. share: of a whole wash phase now; washed: of one so far in this wash; power: what
    a whole one takes out (0..1)."""
    rec = w.ent(eid)
    if share <= 0 or is_liquid_container(rec) or \
            not any(rec.get(key) for key in ("soil_load", "cl_carried", "cl_chem", "cl_used_zones")):
        return
    m = w.mut(eid)
    left = (1.0 - min(0.99, power)) ** share
    if rec.get("soil_load"):
        m["soil_load"] = rnd(float(rec["soil_load"]) * left)
    for key in ("cl_carried", "cl_chem"):
        if rec.get(key):
            m[key] = {k: rnd(float(v) * left) for k, v in sorted(rec[key].items()) if washed < 0.99}
    if washed > 0.99 and power > WELL_WASHED:
        m["cl_used_zones"] = []


def use_sheets(w, tool_id, count=1):
    """One wipe out of a canister, or one sheet off a paper towel roll, per face or cell worked; an empty one does
    nothing."""
    rec = w.ent(tool_id)
    field = {"wipe": "count", "paper": "sheets"}.get(tool_spec(rec).get("kind"))
    if field is None or rec.get(field) is None:
        return
    left = int(rec[field])
    require(left >= count, "It is empty" if left <= 0 else "There are not enough sheets left in it", "resource")
    w.mut(tool_id)[field] = left - count


def load_tool(w, tool_id, amount):
    m = w.mut(tool_id)
    m["soil_load"] = rnd(M.clamp(float(m.get("soil_load", 0.0) or 0.0) + amount))
    m["wear"] = rnd(M.clamp(float(m.get("wear", 0.0) or 0.0) + 0.004))


# ----------------------------------------------------------------------
# misc

def household(w):
    return w.s.get("household", {}) or {}


def deep(value):
    return copy.deepcopy(value)


# ----------------------------------------------------------------------
# realistic perception (kernel v2.4): what action messages and inspect results may say. Every helper returns the
# oracle text unchanged when the env runs oracle perception (ctx.realistic is False), so oracle output is
# byte-for-byte what it was.

def realistic(ctx):
    """True when the action runs under realistic perception."""
    return bool(ctx is not None and getattr(ctx, "realistic", False))


def knows(ctx, eid, level="read"):
    """Oracle: always True. Realistic: the robot's knowledge of the entity as a whole is at least `level` (a read
    label, an inspection); knowledge lapses when the object moves or changes."""
    realism = getattr(getattr(ctx, "env", None), "realism", None)
    if realism is None:
        return True
    from ...kernel.realism import LEVELS
    rec = ctx.w.s["entities"].get(eid)
    if rec is None:
        return False
    return realism.knowledge.entity_level(eid, rec) >= LEVELS.get(level, 1)


def unfamiliar(ctx, eid, rec=None):
    """Realistic perception: the robot takes eid for an unfamiliar (novel) thing it cannot identify -- a novel object or
    a portion of one (the kernel's Realism.novel_unidentified). Such a thing is shown by how it looks only, and is
    moved and inspected but not operated (docs/PERCEPTION.md, review I4), so nothing this domain answers about it may
    depend on what it really is. False in oracle mode and for unknown ids."""
    realism = getattr(getattr(ctx, "env", None), "realism", None)
    if realism is None or not isinstance(eid, str):
        return False
    record = rec if rec is not None else ctx.w.s["entities"].get(eid)
    return record is not None and bool(realism.novel_unidentified(eid, record))


def refuse_unfamiliar(ctx, *eids):
    """The kernel's operation rule for this domain's verbs whose outcome depends on what a thing is (its liquid, its
    lid, its contents): an unfamiliar thing among `eids` is refused with the kernel's one identify-first message
    (kernel.actions.NOVEL_OPERATE_MESSAGE), the same refusal whatever it is. No-op in oracle mode."""
    from ...kernel.actions import NOVEL_OPERATE_MESSAGE
    for eid in eids:
        if unfamiliar(ctx, eid):
            raise ActionError(NOVEL_OPERATE_MESSAGE, "precondition")


def label_known(ctx, bottle):
    """Oracle: True. Realistic: the bottle carries a printed label the robot has read and still knows (so its
    product, dilution and contact time are known); an unread or blank-labelled bottle is just a bottle, and so is one
    with nothing on it but what the robot wrote without knowing it (realism.own_print)."""
    if not realistic(ctx):
        return True
    from ...kernel.realism import own_print
    rec = ctx.w.s["entities"].get(bottle) if bottle else None
    return bool(rec and own_print(rec).get("label_text") and knows(ctx, bottle, "read"))


def product_text(ctx, product, bottle=None):
    """How a message names the product that came out of a bottle: its name (oracle, or a labeled bottle whose label
    the robot has read and still knows); otherwise the bottle itself (its id becomes a handle), so a message never
    identifies an unread or unlabeled look-alike bottle."""
    name = str(product or "water").replace("_", " ")
    if not realistic(ctx):
        return name
    if bottle and bottle in ctx.w.s["entities"]:
        return name if label_known(ctx, bottle) else "what is in " + bottle
    return "the product"


def removed_text(ctx, removed, empty="no change"):
    """Soil taken off by a pass: exact per-kind amounts (oracle) or the kinds that visibly lessened (realistic)."""
    removed = removed or {}
    if not realistic(ctx):
        return ", ".join("{} -{:.2f}".format(k, v) for k, v in sorted(removed.items())) or empty
    if not removed:
        return empty
    kinds = [k.replace("_", " ") for k, v in sorted(removed.items()) if float(v) >= 0.01]
    return ("less " + ", ".join(kinds)) if kinds else "no visible change"


def liters_text(ctx, liters, digits=2):
    """A liquid quantity: exact litres (oracle) or what a camera sees (realistic)."""
    liters = float(liters or 0.0)
    if not realistic(ctx):
        return "{:.{}f} l".format(liters, digits)
    if liters <= 0.003:
        return "none"
    return "a little" if liters < 0.05 else ("some" if liters < 0.3 else "a lot")


def grams_text(ctx, grams, fmt="{:.1f} g"):
    """A debris mass: exact grams (oracle) or a visual amount (realistic)."""
    grams = float(grams or 0.0)
    if not realistic(ctx):
        return fmt.format(grams)
    if grams < 0.5:
        return "hardly anything"
    return "a pinch" if grams < 5.0 else ("a handful" if grams < 60.0 else "a lot")


def wet_text(ctx, eid, value, label="wetness"):
    """A wetness after touching it (drying, blotting): exact (oracle) or the touch reading (realistic: about +-0.04,
    kernel rendering at touch level)."""
    if not realistic(ctx):
        return "{} {:.2f}".format(label, float(value or 0.0))
    shown = ctx.percept_value(eid, "wetness", float(value or 0.0), "touch")
    if isinstance(shown, (int, float)) and not isinstance(shown, bool):
        return "{} about {:.2f}".format(label, shown)
    return "{} {}".format(label, shown if shown is not None else "unknown")


def level_word(value, edges=(0.05, 0.3, 0.6), names=("none", "faint", "noticeable", "strong")):
    """Bucket a 0..1 intensity (odor, smell, residue) into words."""
    value = float(value or 0.0)
    for edge, name in zip(edges, names):
        if value < edge:
            return name
    return names[len(edges)]
