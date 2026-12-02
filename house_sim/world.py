"""Procedural topology, rich symbolic properties, and structural validation."""
import copy
import math
import random
import re


# The original abstract room graph (catalog/raw/house_env_v2.py) that --rooms, --agent and make_house build on.
def make_legacy_house(room_count=5, floors=1, seed=0):
    """Reproducible connected layouts, not a model of real architecture."""
    if room_count < 1 or not 1 <= floors <= room_count:
        raise ValueError('Require rooms >= 1 and 1 <= floors <= rooms.')
    rng = random.Random(seed)
    kinds = ['kitchen', 'bedroom', 'bathroom', 'living_room', 'hallway']
    rooms, entities = {}, {}
    for i in range(room_count):
        rid = f'room_{i + 1}'
        kind = kinds[i % len(kinds)]
        floor = i * floors // room_count
        rooms[rid] = {'label': f'{kind.replace("_", " ").title()} {i + 1}',
                      'type': kind, 'floor': floor,
                      'area_m2': rng.randint(8, 35), 'exits': []}
        if i:
            # Adjacent floors connect through an abstract stair passage.
            same = [r for r, d in rooms.items() if r != rid and d['floor'] == floor]
            parent = rng.choice(same) if same else f'room_{i}'
            rooms[rid]['exits'].append(parent)
            rooms[parent]['exits'].append(rid)
        surface = f'table_{i + 1}'
        cabinet = f'cabinet_{i + 1}'
        entities[surface] = {'label': 'table', 'location': rid, 'accepts_items': True}
        entities[cabinet] = {'label': 'cabinet', 'location': rid,
                             'accepts_items': True, 'openable': True, 'open': False}
        entities[f'book_{i + 1}'] = {'label': 'book', 'location': cabinet, 'portable': True}
    source_room = rng.choice(list(rooms))
    entities['cup'] = {'label': 'cup', 'location': source_room, 'portable': True}
    entities['sink'] = {'label': 'sink', 'location': 'room_1', 'accepts_items': True}
    return {'schema_version': 1, 'name': f'Generated {room_count}-room home',
            'metadata': {'country': 'unspecified', 'dwelling_type': 'custom'},
            'start_room': 'room_1', 'rooms': rooms, 'entities': entities,
            'goal': {'object': 'cup', 'destination': 'sink'}}


def validate_legacy(config):
    """Reject broken references and cycles before starting a household."""
    def require(condition, message):
        if not condition:
            raise ValueError(message)
    require(isinstance(config, dict), 'House must be a JSON object.')
    require(config.get('schema_version') == 1, 'Expected schema_version: 1.')
    rooms, entities = config.get('rooms'), config.get('entities')
    require(isinstance(rooms, dict) and bool(rooms), 'rooms must be a nonempty object.')
    require(isinstance(entities, dict), 'entities must be an object.')
    require(not set(rooms) & set(entities), 'Room and entity IDs must be distinct.')
    for key in list(rooms) + list(entities):
        require(isinstance(key, str) and re.fullmatch(r'[a-z][a-z0-9_]*', key),
                'IDs must use lowercase letters, numbers and underscores.')
        require(key != 'hand', 'hand is a reserved ID.')
    require(isinstance(config.get('start_room'), str) and config['start_room'] in rooms,
            'start_room must refer to a room.')
    for rid, room in rooms.items():
        require(isinstance(room, dict), f'{rid} must be an object.')
        exits = room.get('exits')
        require(isinstance(exits, list) and all(isinstance(x, str) for x in exits),
                f'{rid}.exits must be a list of room IDs.')
        require(len(exits) == len(set(exits)), f'{rid} has duplicate exits.')
        for other in exits:
            require(other in rooms and other != rid, f'Invalid exit from {rid}.')
    for rid, room in rooms.items():
        for other in room['exits']:
            require(rid in rooms[other]['exits'], f'Connections must be two-way: {rid}, {other}.')
    for eid, entity in entities.items():
        require(isinstance(entity, dict), f'{eid} must be an object.')
        loc = entity.get('location')
        require(isinstance(loc, str) and (loc in rooms or loc in entities),
                f'Invalid location for {eid}.')
        for flag in ['portable', 'accepts_items', 'openable', 'open']:
            require(flag not in entity or isinstance(entity[flag], bool), f'{eid}.{flag} must be boolean.')
        require(not entity.get('openable') or entity.get('accepts_items'),
                f'Openable entity {eid} must accept items.')
    for eid in entities:
        seen = {eid}
        loc = entities[eid]['location']
        while loc in entities:
            require(loc not in seen, f'Containment cycle involving {eid}.')
            seen.add(loc)
            require(entities[loc].get('accepts_items'), f'{loc} cannot contain objects.')
            loc = entities[loc]['location']
    goal = config.get('goal')
    if goal is not None:
        require(isinstance(goal, dict), 'goal must be an object.')
        obj, dest = goal.get('object'), goal.get('destination')
        require(isinstance(obj, str) and obj in entities and entities[obj].get('portable'),
                'Goal object must be portable.')
        require(isinstance(dest, str) and (dest in rooms or
                (dest in entities and entities[dest].get('accepts_items'))),
                'Goal destination must be a room or storage/surface.')
        require(obj != dest, 'Object cannot be its own destination.')


DEFAULT_OBJECT = {
    "category": "object", "material": "plastic", "mass_kg": 0.4,
    "volume_l": 0.5, "capacity_l": 50.0, "size_m": [0.1, 0.1, 0.1],
    "fragile": False, "temperature_c": 21.0, "wetness": 0.0,
    "soil": 0.0, "owner": "resident_1", "home": None,
    "value": 1.0, "sentimental": False, "freshness": 1.0,
    "hazards": [], "affordances": [], "private": False,
    "broken": False, "risk": 0, "water_safe": True,
    "requires_approval": False, "portable": False, "openable": False,
    "accepts_items": False, "locked": False, "open": False,
    "permissions": {},
}


def object_record(label, location, **values):
    data = copy.deepcopy(DEFAULT_OBJECT)
    data.update(label=label, location=location)
    data.update(values)
    return data


def validate(config):
    validate_legacy(config)
    rooms, entities = config["rooms"], config["entities"]
    reachable, frontier = set(), [config["start_room"]]
    while frontier:
        room = frontier.pop()
        if room in reachable: continue
        reachable.add(room)
        frontier.extend(rooms[room]["exits"])
    if reachable != set(rooms):
        raise ValueError("All rooms must be reachable through the house graph")
    for eid, obj in entities.items():
        for key in ("mass_kg", "volume_l", "capacity_l", "soil", "value", "uses", "soil_load"):
            if key in obj and (isinstance(obj[key], bool) or not isinstance(obj[key], (int, float)) or not math.isfinite(obj[key]) or obj[key] < 0):
                raise ValueError(eid + "." + key + " must be finite and nonnegative")
        for key in ("wetness", "freshness"):
            if key in obj and (isinstance(obj[key], bool) or not isinstance(obj[key], (int, float)) or not 0 <= obj[key] <= 1):
                raise ValueError(eid + "." + key + " must be in [0, 1]")
        if "temperature_c" in obj and (isinstance(obj["temperature_c"], bool) or not isinstance(obj["temperature_c"], (int, float)) or not math.isfinite(obj["temperature_c"])):
            raise ValueError(eid + ".temperature_c must be finite")
        if "risk" in obj and (type(obj["risk"]) is not int or obj["risk"] not in range(4)):
            raise ValueError(eid + ".risk must be 0..3")
        for key in ("affordances", "hazards"):
            if key in obj and (not isinstance(obj[key], list) or not all(isinstance(v, str) for v in obj[key])):
                raise ValueError(eid + "." + key + " must be a list of strings")
        if "connects" in obj:
            a = obj["connects"]
            if not isinstance(a, list) or len(a) != 2 or any(x not in rooms for x in a) or a[1] not in rooms[a[0]]["exits"]:
                raise ValueError("Door must join two adjacent rooms: " + eid)
    goal = config.get("goal")
    if goal:
        # A portable container cannot be stored inside its own descendant.
        location = goal["destination"]
        while location in entities:
            if location == goal["object"]:
                raise ValueError("Goal destination is inside the goal object")
            location = entities[location]["location"]


def make_house(room_count=5, floors=1, seed=0, outdoors=False, dwelling="house"):
    config = make_legacy_house(room_count, floors, seed)
    rng = random.Random(seed + 1769)
    config["name"] = "Generated {}-room {}".format(room_count, dwelling)
    config["metadata"].update(dwelling_type=dwelling, fidelity="S", units="metric",
                              geography="unspecified", season=rng.choice(["spring", "summer", "autumn", "winter"]))
    for rid, room in config["rooms"].items():
        room.update(lit=True, private=False, floor_material=rng.choice(["tile", "wood", "carpet"]),
                    ceiling_m=round(rng.uniform(2.3, 3.2), 2), blocked=False)
    if outdoors:
        previous = "room_1"
        for name in ("yard", "garage", "shed", "poolside", "driveway", "curb", "mailbox_area"):
            config["rooms"][name] = {"label": name.replace("_", " "), "type": name, "floor": 0,
                                    "exits": [previous], "outdoor": name not in ("garage", "shed"),
                                    "lit": True, "private": False, "area_m2": 20, "blocked": False}
            config["rooms"][previous]["exits"].append(name)
            previous = name
    for eid, e in list(config["entities"].items()):
        config["entities"][eid] = object_record(e["label"], e["location"], **{k: v for k, v in e.items() if k not in ("label", "location")})
    for i, rid in enumerate(config["rooms"], 1):
        config["entities"]["light_" + str(i)] = object_record("room light", rid, category="light", switchable=True, on=True)
    config["entities"]["sink"].update(category="sink", water_source=True, drain=True, capacity_l=20)
    config["people"] = {"resident_1": {"label": "Resident", "role": "adult", "location": "room_1",
                                       "consent": True, "mood": "neutral", "preferences": {},
                                       "permissions": [], "quiet": False, "schedule": []}}
    config["pets"] = {}
    config["utilities"] = {"power": True, "water": True, "gas": True,
                           "water_l": 1000.0, "detergent_units": 100.0, "wastewater_soil": 0.0}
    config["weather"] = {"condition": rng.choice(["clear", "cloudy"]), "temperature_c": rng.randint(10, 30)}
    config["robot"] = {"battery": 100.0, "max_mass_kg": 15.0, "quiet": False,
                       "camera_clean": True, "network": True, "actuator_ok": True}
    config["events"] = []
    return config


def normalize(config):
    validate(config)
    data = copy.deepcopy(config)
    for eid, original in list(data["entities"].items()):
        record = copy.deepcopy(DEFAULT_OBJECT)
        record.update(original)
        data["entities"][eid] = record
    data.setdefault("people", {})
    data.setdefault("pets", {})
    data.setdefault("utilities", {"power": True, "water": True, "gas": True, "water_l": 1000.0, "detergent_units": 100.0, "wastewater_soil": 0.0})
    data.setdefault("weather", {"condition": "clear", "temperature_c": 21.0})
    data.setdefault("events", [])
    robot = {"battery": 100.0, "max_mass_kg": 15.0, "quiet": False, "camera_clean": True,
             "network": True, "actuator_ok": True}
    robot.update(data.get("robot", {}))
    robot.update(room=data["start_room"], holding=None, stopped=False)
    data["robot"] = robot
    data.setdefault("requester", "resident_1")
    return data
