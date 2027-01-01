"""Procedural household generator (docs/GENERATOR.md).

generate_house(seed, gen=1|2, dwelling=None, floors=None, bedrooms=None, bathrooms=None,
               features=(), require=(), residents="random"|"minimal"|"none"|[...]|{"composition": name},
               pets="random"|"none"|[...], start="2026-10-09T10:00:00", region=None, furnish=True)

Order: structural layout -> core furniture -> domain furnishers (registered with
@furnisher, ordered) -> robot. Results are cached per argument set and deep-copied.

gen=1 (the default) is the generation every verified spec uses; its output is pinned by
tests/data/gen1_digests.json. gen=2 (docs/design/TIER1_SWEEP.md section 14) adds the household
composition (generator/profile.py) drawn before the structure, exterior porch steps, the weather
process and clock model 2 (generator/climate.py), resident profiles, habits and schedules, and the
generation-2 furnishers (generator/furnishings.py, generator/belongings.py; orders 60 and 101-103)
that return at once for generation 1.
"""
import copy
import datetime
import hashlib
import json
import random

from ..kernel.plugins import FURNISHERS, load_domains
from ..kernel.registry import default_registry
from ..kernel.world import clone
from . import furnish_core  # noqa: F401  (registers the core furnisher)
from . import belongings, furnishings  # noqa: F401  (generation-2 furnishers; they return at once for gen 1)
from . import climate, profile
from .layout import build_structure, default_pets, default_residents, finish_structure
from .place import Placer

_CACHE = {}
GENERATIONS = (1, 2)
# what a house block may say besides _generate's own arguments
OPTIONS = ("dwelling", "floors", "bedrooms", "bathrooms", "features", "require", "residents", "pets")
REGIONS = {
    "us": {"units": "imperial", "voltage": 120, "washer": "top_load", "stove": "electric", "shoes_off": False},
    "uk": {"units": "metric", "voltage": 230, "washer": "front_load", "stove": "induction", "shoes_off": False},
    "eu": {"units": "metric", "voltage": 230, "washer": "front_load", "stove": "induction", "shoes_off": True},
    "jp": {"units": "metric", "voltage": 100, "washer": "top_load", "stove": "gas", "shoes_off": True},
    "ca": {"units": "metric", "voltage": 120, "washer": "front_load", "stove": "gas", "shoes_off": True},
}

# generation 1 is pinned (tests/data/gen1_digests.json): there these types keep the volume of the 20 l carrier they come from
GEN1_CARRIER_L = 30.0
GEN1_CARRIERS = ("battery_organizer", "compost_caddy", "egg_carton", "fruit_bowl", "jewelry_box", "knife_block", "liner_box",
                 "utensil_crock")

ADDRESS_SALT = "house_ai/address/v1"


def house_address(rooms, connections):
    """The printed street address ("<100-999> Example Lane"): a domain-separated hash of the house's structure (its
    rooms and connections, which the robot can see for itself), never of the seed. So reading it tells nothing about
    the seed (no seed residue, no prefilter for a seed search) and nothing about a task's variant, which comes from its
    own hash of spec id and seed (tasks/spec.py variant_index; review H5 / I1)."""
    digest = hashlib.sha256((ADDRESS_SALT + "|" + json.dumps([rooms, connections], sort_keys=True, default=str))
                            .encode("utf-8")).digest()
    return "{} Example Lane".format(100 + int.from_bytes(digest[:8], "big") % 900)


def generate_house(seed=0, disk=False, **opts):
    """disk: a house this process has not built yet may come from the disk cache and is kept there (disk_cache.py: a
    public seed's only)."""
    # arguments by name; a record inside them in its own key order, which the house keeps
    key = json.dumps({"seed": seed, **{k: (sorted(v) if isinstance(v, (set, tuple)) else v)
                                       for k, v in sorted(opts.items())}}, default=str)
    if key not in _CACHE:
        _CACHE[key] = _from_disk(seed, opts) if disk else _generate(seed, **opts)
        if len(_CACHE) > 64:
            _CACHE.pop(next(iter(_CACHE)))
    return clone(_CACHE[key])


def _from_disk(seed, opts):
    from . import disk_cache
    try:
        disk_cache.house_key(seed, opts)
    except TypeError:                   # an argument that is no plain value (a registry, a report list)
        return _generate(seed, **opts)
    return disk_cache.house(seed, opts)


def _gen1_types(registry):
    """The registry as generation 1 sees it (GEN1_CARRIERS); the given one stays as it is."""
    old = copy.copy(registry)
    old._cache = dict(registry._cache)
    for name in GEN1_CARRIERS:
        if registry.known(name):
            old._cache[name] = dict(registry.resolve(name), volume_l=GEN1_CARRIER_L)
    return old


def _check_options(gen, furnish, start, opts):
    """Refuse what no house can be built from as asked (docs/GENERATOR.md: a ValueError, never another house)."""
    if type(gen) is not int or gen not in GENERATIONS:
        raise ValueError("gen must be 1 or 2, not {!r}".format(gen))
    if not isinstance(furnish, bool):
        raise ValueError("furnish must be True or False, not {!r}".format(furnish))
    unknown = sorted(set(opts) - set(OPTIONS))
    if unknown:
        raise ValueError("Unknown house options: " + ", ".join(unknown))
    for name in ("floors", "bedrooms", "bathrooms"):
        if opts.get(name) is not None and not (type(opts[name]) is int and opts[name] > 0):
            raise ValueError("{} must be a whole number above 0, not {!r}".format(name, opts[name]))
    for name in ("features", "require"):
        names = opts.get(name, ())
        if not isinstance(names, (list, tuple, set)) or not all(isinstance(n, str) for n in names):
            raise ValueError("{} must be a list of names, not {!r}".format(name, names))
    when = datetime.datetime.fromisoformat(start) if isinstance(start, str) else None
    if when is None or when.tzinfo or not 1 < when.year < 9999:
        raise ValueError("start must be a local date and time in ISO form without a UTC offset, not {!r}".format(start))
    for name in ("residents", "pets"):
        records = opts.get(name)
        if not isinstance(records, list):
            continue
        for record in records:
            if not isinstance(record, dict) or not isinstance(record.get("id"), str):
                raise ValueError("{}: a record needs an id: {!r}".format(name, record))
            age = record.get("age")
            if age is not None and (isinstance(age, bool) or not isinstance(age, (int, float)) or not 0 <= age <= 130):
                raise ValueError("{}: {} has the age {!r}".format(name, record["id"], age))
            for key, kind in (("preferences", dict), ("profile", dict), ("role", str), ("relation", str), ("species", str)):
                if not isinstance(record.get(key, kind()), kind):
                    raise ValueError("{}: {}.{} must be {}".format(name, record["id"], key,
                                                                   "a text" if kind is str else "an object"))
        if len({record["id"] for record in records}) != len(records):
            raise ValueError("{}: two records have one id".format(name))


def _generate(seed, registry=None, furnish=True, start="2026-10-09T10:00:00", region=None, report=None, trace=None, gen=1, **opts):
    """report: optional list that receives layout-audit warnings (strings; generation 2 adds "note gen2 ..." lines for
    belongings and furnishings it skipped); trace: optional dict that receives {entity id: furnisher name} for
    entities each furnisher created (tools/layout_audit.py)."""
    _check_options(gen, furnish, start, opts)
    if region not in (None,) + tuple(REGIONS):
        raise ValueError("Unknown region {!r} (known: {})".format(region, ", ".join(sorted(REGIONS))))
    load_domains()
    registry = registry or default_registry()
    if gen == 1:
        registry = _gen1_types(registry)
    rng = random.Random("house:{}".format(seed))
    structure = opts
    if gen >= 2:
        # the region comes first so the composition can use its pet shares and names; the composition comes before
        # the structure because it decides how many bedrooms the house needs (sweep 14.2)
        region = region or rng.choice(sorted(REGIONS))
        composition = profile.compose(random.Random("profile:{}".format(seed)), dict(opts, region=region))
        structure = dict(opts, min_bedrooms=composition["bedrooms"], exterior_steps=True)
    builder, plan, entry, living, hubs = build_structure(seed, structure, registry)
    finish_structure(builder, plan, registry)
    region = region or rng.choice(sorted(REGIONS))
    gas = plan["dwelling"] != "apartment" or rng.random() < 0.3
    weather = None if gen >= 2 else {"condition": rng.choice(["clear", "clear", "cloudy"]), "temperature_c": rng.randint(8, 24),
                                     "wind_mps": rng.choice([1, 2, 3, 5])}
    config = {
        "schema_version": 2,
        "name": "Generated {} ({} floors, {} bedrooms)".format(plan["dwelling"], plan["floors"], plan["bedrooms"]),
        "metadata": dict(REGIONS[region], dwelling_type=plan["dwelling"], region=region, floors=plan["floors"],
                         bedrooms=plan["bedrooms"], bathrooms=plan["bathrooms"], features=sorted(plan["features"]),
                         fidelity="S/G", address=house_address(builder.rooms, builder.connections)),
        "clock": {"start": start, "hemisphere": "north"},
        "start_room": living,
        "rooms": builder.rooms,
        "connections": builder.connections,
        "entities": builder.entities,
        "people": {}, "pets": {},
        "utilities": {"power": True, "water": True, "gas": gas,
                      "main_water_open": True, "main_gas_open": True, "water_l": 100000.0, "indoor_temp_c": 21.0},
        "weather": weather,
        "events": [], "household": {"rules": [], "routines": {}}, "user_simulator": {},
    }
    furnisher_opts = dict(opts, plan=plan, region=region, gen=gen)
    if gen >= 2:
        season = climate.apply(config, seed, region, start)
        config["people"] = profile.people_records(rng, composition, config["rooms"], living)
        config["pets"] = profile.pet_records(rng, composition, config["rooms"])
        profile.apply_profiles(random.Random("profile:{}:people".format(seed)), config, composition, start, season, region,
                               beds=furnish)
        furnisher_opts.update(season=season, notes=report)
    else:
        config["people"] = default_residents(rng, opts, config["rooms"], living)
        config["pets"] = default_pets(rng, opts, config["rooms"])
    for who, record in list(config["people"].items()) + list(config["pets"].items()):
        if "location" in record and record["location"] not in list(config["rooms"]):
            raise ValueError("{} is in {!r}, which this house does not have".format(who, record["location"]))
    placer = Placer(config, registry, rng)
    # The robot's dock goes in first so every later placement keeps it reachable (the robot must be able to
    # leave it with 4-connected moves).
    dock = placer.furniture(living, "robot_dock", eid="robot_dock_1", wall=True)
    config["robot"] = {"room": living, "pos": None}
    if dock:
        config["robot"]["pos"] = list(config["entities"][dock]["pos"])
        config["robot"]["docked"] = True
        config["robot"]["home"] = dock
    if furnish:
        for _, name, fn in FURNISHERS:
            before = set(config["entities"]) if trace is not None else None
            fn(config, random.Random("furnish:{}:{}".format(seed, name)), dict(furnisher_opts), registry)
            if trace is not None:
                for eid in set(config["entities"]) - before:
                    trace[eid] = name
    from .repair import repair_layout
    repair_layout(config, placer, report)
    if gen >= 2:
        config["metadata"]["gen"] = 2
    return config
