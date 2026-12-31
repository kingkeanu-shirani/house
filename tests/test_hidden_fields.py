"""What the robot is never shown. tests/data/hidden_fields.json lists every field the kernel or a domain hides: on any
thing, or on the named types ([[types], [fields]]). Each is given a value nobody can mistake, and a robot with
realistic perception looks at the thing, examines it and handles it: neither the field nor its value may come back, in
what it sees, in a refusal or in any other message. A field taken off a domain's "hidden" list is found here; one that
is put on it belongs in the table as well. Of a room the robot sees only what is declared, so that needs no list."""
import copy
import json
import unittest
from pathlib import Path

from house_sim.kernel.engine import HouseEnv
from house_sim.kernel.plugins import load_domains
from house_sim.kernel.realism import DEFAULT_TIERS, MEASURE
from house_sim.kernel.registry import TYPE_DIR, default_registry
from tests.test_harm_rules import config

TABLE = json.loads((Path(__file__).resolve().parent / "data" / "hidden_fields.json").read_text(encoding="utf-8"))
NUMBER, WORD = 6173.25, "zqxj"                      # no thing has such a value of its own
MARKS = ("6173", WORD)
# fields the house reads as something else than a number, or that would take the thing out of sight; a smell's kind is
# hidden by name only, for its word is what a nose tells
OTHER = dict({name: {} for name in ("buttons", "faucet", "glass_ice_mm", "mech", "mulch", "plumb", "pretreat", "seams",
                                    "soil_faces")},
             grid=[], timers=[], secret_fields=[], controls=[], opens=[], freshness=0.6173,
             wetness=0.6173, risk=2, age_s=0.0, out_by=0.0, started_s=0.0, hidden=False, odor_kind="smoke")
ACTS = ("inspect", "read", "pick_up", "open")


def marked(own, fields):
    """The fields with their marks: a word where the type has a word, a number where it has a number or nothing. A
    list, a dict or a yes / no of the type's own stays as it is: there the name has to do."""
    out = {}
    for field in fields:
        head, _, part = field.partition(".")
        value = copy.deepcopy(own.get(head))
        if part:
            value = dict(value if isinstance(value, dict) else {}, **dict(out.get(head) or {}, **{
                part: copy.deepcopy(OTHER.get(part, NUMBER))}))
        elif head in OTHER:
            value = copy.deepcopy(OTHER[head])
        elif isinstance(value, str):
            value = WORD
        elif value is None or isinstance(value, (int, float)) and not isinstance(value, bool):
            value = NUMBER
        out[head] = value
    return out


def shown(record, fields, *told):
    """The fields the record names and the marks in what was told."""
    def has(field):
        head, _, part = field.partition(".")
        return head in record and (not part or isinstance(record[head], dict) and part in record[head])
    text = json.dumps(told, default=str)
    return {field for field in fields if has(field)} | {mark for mark in MARKS if mark in text}


def house(**row):
    return HouseEnv(config(row), None, 0, trace=False, perception="realistic")


def leaks(type_name, fields):
    """What of these fields of a thing of the type comes back to the robot beside it."""
    own = default_registry().make(type_name, "kitchen")
    props = dict({"label_text": "a label"}, **marked(own, fields))      # read, it tells a look-alike from the others
    env = house(things={"probe": [type_name, "kitchen", dict(props, pos=[3, 3])]})
    handle, state = env.realism.handles.handle("probe"), env.world.s
    found = shown(env.realism.perceive_record(state, "probe", state["entities"]["probe"], level_floor=MEASURE), fields)
    seen = env.observe()
    for act in (None,) + ACTS:
        message = ""
        if act:
            result = env.step(act, handle)
            seen, message = result["observation"], result["message"]
        found |= shown(seen["visible_entities"].get(handle) or {}, fields, seen, message)
    return found


class HiddenFields(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        load_domains()

    def test_the_table_names_every_hidden_field(self):
        missing = set(DEFAULT_TIERS["hidden"]) - set(TABLE["any"]["kernel"])
        for path in sorted(TYPE_DIR.glob("*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            listed = TABLE["types"].get(path.stem, [])
            missing |= set((data.get("field_tiers") or {}).get("hidden", ())) - set(TABLE["any"].get(path.stem, ()))
            for name, spec in data["types"].items():
                known = {field for types, fields in listed if name in types for field in fields}
                missing |= {(name, field) for field in (spec.get("perception") or {}).get("hidden", ())
                            if field not in known}
        self.assertEqual(missing, set(), "add them to tests/data/hidden_fields.json")

    def test_fields_hidden_on_any_thing(self):
        for domain, fields in TABLE["any"].items():
            with self.subTest(domain):
                self.assertEqual(leaks("generic_item", fields), set())

    def test_fields_hidden_on_a_type(self):
        for domain, groups in TABLE["types"].items():
            for types, fields in groups:
                for name in types:
                    with self.subTest(domain + ": " + name):
                        self.assertEqual(leaks(name, fields), set())

    def test_a_room_shows_only_what_is_declared(self):
        env = house(rooms={"kitchen": {"draught": NUMBER}})
        self.assertEqual(shown(env.observe()["room"], ["draught"], env.observe()), set())


if __name__ == "__main__":
    unittest.main()
