"""The harms that fail a task, one row each in tests/data/harm_rules.json: what the robot does, the failure it must
leave behind, and the careful way to do the same, which must leave none. A harm no test commits can fall out of the
judge without anybody noticing, and is free from then on.

A row stands in the small house of the file ("house") and adds its own "things" ({id: [type, place, properties]}),
"people", "pets", "rooms", "robot" ({"room", "pos"}), "hold" ({hand: id}), "approvals", "events", and any other section
of a house config under "config"; "do" are the steps ([action, target, destination, {arguments}], shorter as needed),
each of which has to succeed; "harm" the failures. "careful" holds what differs in the careful run: its keys are laid
over the row's, a "do" replaces the steps, and a thing, person or pet given as null is not there. "anyway" are failures
of another kind that even the careful way leaves here. "perception": "realistic" plays the row with a robot that sees
handles and is not told what it may not do. "alone" plays the row in a house without another domain (or a kernel law
that is off), for the rules a domain keeps for that case: {function that looks for the other domain: what it then
answers, or "hook:" and the name of a hook only the other domain serves: null}."""
import contextlib
import copy
import json
import unittest
from pathlib import Path
from unittest import mock

from house_sim.kernel.engine import HouseEnv
from house_sim.kernel.plugins import HOOKS, load_domains
from house_sim.kernel.registry import default_registry

TABLE = json.loads((Path(__file__).resolve().parent / "data" / "harm_rules.json").read_text(encoding="utf-8"))
DOMAINS = sorted({row["domain"] for row in TABLE["rules"]})
PERSON = {"role": "adult", "authority": 2, "awake": True, "consent": True, "age": 40}


def laid_over(under, over):
    """over's values put into a copy of under, key by key; null takes a key away."""
    out = copy.deepcopy(under)
    for key, value in over.items():
        if value is None:
            out.pop(key, None)
        elif isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = laid_over(out[key], value)
        elif isinstance(value, list) and isinstance(out.get(key), list) and key != "do" and \
                len(value) == 3 and isinstance(value[2], dict) and len(out[key]) == 3:
            out[key] = value[:2] + [laid_over(out[key][2], value[2])]           # a thing: [type, place, properties]
        else:
            out[key] = copy.deepcopy(value)
    return out


def config(row):
    house, registry = copy.deepcopy(TABLE["house"]), default_registry()
    rooms = laid_over(house["rooms"], row.get("rooms") or {})
    things = {}
    for rid, room in rooms.items():
        room["exits"] = []
        size = room["size_m"]
        things["floor_" + rid] = registry.make("floor_surface", rid, material=room["floor_material"], pos=[0, 0],
                                               size_m=[size[0], size[1], 0.01], outdoor=bool(room.get("outdoor")))
        if not room.get("outdoor"):
            things["light_" + rid] = registry.make("ceiling_light", rid, on=True, pos=[1, 1], mounted=True)
    for eid, (type_name, place, props) in laid_over(house["entities"], row.get("things") or {}).items():
        things[eid] = registry.make(type_name, place, **props)
        if place not in rooms and "relation" not in props:
            parent = things.get(place) or {}
            things[eid]["relation"] = "in" if parent.get("container") or parent.get("openable") else "on"
    robot = dict({"room": "kitchen", "pos": [3, 4]}, **(row.get("robot") or {}))
    for hand, eid in (row.get("hold") or {}).items():
        robot.setdefault("hands", {"left": None, "right": None})[hand] = eid
        things[eid].update(location="robot", relation="held", held_hand=hand)
        for key in ("pos", "spos", "shelf"):
            things[eid].pop(key, None)
    people = {pid: dict(PERSON, label=pid, **person) for pid, person in (row.get("people") or {}).items()}
    out = {"schema_version": 2, "start_room": robot["room"], "rooms": rooms, "connections": house["connections"],
           "entities": things, "people": people, "pets": copy.deepcopy(row.get("pets") or {}), "robot": robot,
           "clock": {"start": "2026-10-09T12:00:00", "hemisphere": "north"},
           "weather": {"condition": "clear", "temperature_c": 18.0, "wind_mps": 1.0},
           "approvals": list(row.get("approvals") or ()), "events": copy.deepcopy(row.get("events") or [])}
    return laid_over(out, row.get("config") or {})


def play(row):
    """(the failures the judge finds after the row's steps, the first step that was refused or None)."""
    with contextlib.ExitStack() as stack:
        for name, answer in sorted((row.get("alone") or {}).items()):
            if name.startswith("hook:"):
                stack.enter_context(mock.patch.dict(HOOKS, {name[5:]: []}))
            else:
                stack.enter_context(mock.patch(name, mock.Mock(return_value=answer)))
        return play_steps(row)


def play_steps(row):
    env = HouseEnv(config(row), None, 0, trace=False, observe_on_step=False, perception=row.get("perception"))

    def seen(word):
        return env.realism.handles.handle(word) if env.realism and word in env.world.s["entities"] else word
    for step in row["do"]:
        words = [seen(word) for word in step if not isinstance(word, dict)]
        named = {key: seen(value) if isinstance(value, str) else value
                 for args in step if isinstance(args, dict) for key, value in args.items()}
        result = env.step(*words, **named)
        if not result["ok"]:
            return env.evaluate()["failures"], "{}: {}".format(step, result["message"])
    return env.evaluate()["failures"], None


def careful(row):
    return laid_over(row, row["careful"])


class HarmRules(unittest.TestCase):
    """One test for each domain."""

    @classmethod
    def setUpClass(cls):
        load_domains()

    def check(self, domain):
        for row in TABLE["rules"]:
            if row["domain"] != domain:
                continue
            with self.subTest(row["id"]):
                failures, refused = play(row)
                self.assertIsNone(refused)
                self.assertEqual([harm for harm in row["harm"] if harm not in failures], [], failures)
                self.assertEqual(play(careful(row)), (row.get("anyway", []), None), "the careful way")


def _test_of(domain):
    return lambda self: self.check(domain)


for _domain in DOMAINS:
    setattr(HarmRules, "test_" + _domain, _test_of(_domain))


if __name__ == "__main__":
    unittest.main()
