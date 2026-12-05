"""kernel/util.py (docs/KERNEL_API.md "Shared helpers"): each helper's docstring contract, and that every domain name
that used to hold a copy is now the util function itself. Plain dicts and small fakes only; no house is built."""
import importlib
import math
import unittest
from types import SimpleNamespace

from house_sim.kernel import util
from house_sim.kernel.dialogue import Subject
from house_sim.kernel.plugins import load_domains

# (module, the name it binds, the util function): every '+from ...kernel.util import' line of the helper commits.
BINDINGS = (
    ("house_sim.kernel.body_faults", "_now", "time_s"),
    ("house_sim.kernel.phys.processes", "num", "finite_num"),
    ("house_sim.kernel.phys.support", "num", "finite_num"),
    ("house_sim.systems.admin_inventory.common", "reads", "index_reads"),
    ("house_sim.systems.admin_inventory.hardening", "_rec", "entity_record"),
    ("house_sim.systems.admin_inventory.routes", "_entity", "subject_entity"),
    ("house_sim.systems.appliances_cooking.common", "now", "time_s"),
    ("house_sim.systems.appliances_cooking.common", "num", "num"),
    ("house_sim.systems.appliances_cooking.common", "rnd", "rnd"),
    ("house_sim.systems.appliances_cooking.hardening", "_record", "entity_record"),
    ("house_sim.systems.appliances_cooking.routes", "_entity", "subject_entity"),
    ("house_sim.systems.cleaning.furnish", "_first", "placer_first"),
    ("house_sim.systems.cleaning.hardening", "_number", "is_number"),
    ("house_sim.systems.cleaning.routes", "_entity", "subject_entity"),
    ("house_sim.systems.cleaning.state", "now", "time_s"),
    ("house_sim.systems.cleaning.state", "robot_acting", "robot_acting"),
    ("house_sim.systems.climate.common", "geometric", "geometric"),
    ("house_sim.systems.climate.common", "index_reads", "index_reads"),
    ("house_sim.systems.climate.common", "is_outdoor", "is_outdoor"),
    ("house_sim.systems.climate.common", "rnd", "rnd"),
    ("house_sim.systems.climate.common", "robot_acting", "robot_acting"),
    ("house_sim.systems.climate.hardening", "_record", "entity_record"),
    ("house_sim.systems.climate.routes", "_entity", "subject_entity"),
    ("house_sim.systems.electrical.common", "num", "num"),
    ("house_sim.systems.electrical.common", "people_in", "people_in"),
    ("house_sim.systems.electrical.common", "robot_acting", "robot_acting"),
    ("house_sim.systems.electrical.hardening", "_record", "entity_record"),
    ("house_sim.systems.electrical.scenarios", "_state", "setup_state"),
    ("house_sim.systems.electrical.sightlines", "geometric", "geometric"),
    ("house_sim.systems.manipulation.common", "num", "finite_num"),
    ("house_sim.systems.manipulation.furnish", "_first", "placer_first"),
    ("house_sim.systems.manipulation.verify", "_rec", "entity_record"),
    ("house_sim.systems.mechanisms.common", "clamp", "clamp"),
    ("house_sim.systems.mechanisms.common", "geometric", "geometric"),
    ("house_sim.systems.mechanisms.common", "is_outdoor", "is_outdoor"),
    ("house_sim.systems.mechanisms.common", "num", "num"),
    ("house_sim.systems.mechanisms.common", "robot_acting", "robot_acting"),
    ("house_sim.systems.mechanisms.hardening", "_rec", "entity_record"),
    ("house_sim.systems.navigation_robot.common", "geometric", "geometric"),
    ("house_sim.systems.navigation_robot.common", "index_reads", "index_reads"),
    ("house_sim.systems.navigation_robot.common", "now", "state_time_s"),
    ("house_sim.systems.navigation_robot.common", "num", "num"),
    ("house_sim.systems.navigation_robot.scenarios", "_state", "setup_state"),
    ("house_sim.systems.outdoor_plants.common", "clamp", "clamp"),
    ("house_sim.systems.outdoor_plants.common", "index_reads", "index_reads"),
    ("house_sim.systems.outdoor_plants.common", "realistic", "realistic"),
    ("house_sim.systems.outdoor_plants.common", "robot_acting", "robot_acting"),
    ("house_sim.systems.people.helpers", "_first", "setup_first"),
    ("house_sim.systems.people.helpers", "_state", "setup_state"),
    ("house_sim.systems.pets.common", "geometric", "geometric"),
    ("house_sim.systems.pets.common", "index_reads", "index_reads"),
    ("house_sim.systems.pets.common", "is_outdoor", "is_outdoor"),
    ("house_sim.systems.pets.common", "robot_acting", "robot_acting"),
    ("house_sim.systems.plumbing_liquids.common", "clamp", "clamp"),
    ("house_sim.systems.plumbing_liquids.common", "now", "time_s"),
    ("house_sim.systems.plumbing_liquids.common", "num", "num"),
    ("house_sim.systems.plumbing_liquids.hardening", "_number", "is_number"),
    ("house_sim.systems.plumbing_liquids.scenarios", "_first", "setup_first"),
    ("house_sim.systems.plumbing_liquids.seen", "realistic", "realistic"),
    ("house_sim.systems.safety.common", "index_reads", "index_reads"),
    ("house_sim.systems.safety.common", "now", "state_time_s"),
    ("house_sim.systems.safety.common", "people_in", "people_in"),
    ("house_sim.systems.safety.common", "realistic_ctx", "realistic"),
    ("house_sim.systems.safety.hardening", "_number", "is_number"),
    ("house_sim.systems.safety.hardening", "_record", "entity_record"),
    ("house_sim.systems.textiles_laundry.hardening", "_number", "is_number"),
    ("house_sim.systems.textiles_laundry.model", "now", "time_s"),
    ("house_sim.systems.textiles_laundry.routes", "_entity", "subject_entity"),
    ("house_sim.systems.tools_vehicles.common", "index_reads", "index_reads"),
    ("house_sim.systems.tools_vehicles.common", "now", "time_s"),
    ("house_sim.systems.tools_vehicles.common", "realistic", "realistic"),
    ("house_sim.systems.tools_vehicles.common", "robot_acting", "robot_acting"),
    ("house_sim.systems.tools_vehicles.furnish", "_first", "placer_first"),
)
# (module, the name it binds, the module and function it now is): the task-layer helpers (house_sim/tasks/skills.py)
# and the room_of wrappers that only forwarded to root_room.
OTHER_BINDINGS = (
    ("house_sim.systems.appliances_cooking.common", "room_of", "house_sim.kernel.predicates", "root_room"),
    ("house_sim.systems.appliances_cooking.skills", "_err", "house_sim.tasks.skills", "plan_error"),
    ("house_sim.systems.appliances_cooking.skills", "_stand", "house_sim.tasks.skills", "_stand"),
    ("house_sim.systems.cleaning.skills", "_held", "house_sim.tasks.skills", "held_items"),
    ("house_sim.systems.cleaning.skills", "_stand", "house_sim.tasks.skills", "_stand"),
    ("house_sim.systems.food.skills", "_plan_error", "house_sim.tasks.skills", "plan_error"),
    ("house_sim.systems.mechanisms.common", "room_of", "house_sim.kernel.predicates", "root_room"),
    ("house_sim.systems.mechanisms.skills", "_plan_error", "house_sim.tasks.skills", "plan_error"),
    ("house_sim.systems.navigation_robot.common", "room_of", "house_sim.kernel.predicates", "root_room"),
    ("house_sim.systems.outdoor_plants.skills", "_err", "house_sim.tasks.skills", "plan_error"),
    ("house_sim.systems.plumbing_liquids.skills", "_err", "house_sim.tasks.skills", "plan_error"),
    ("house_sim.systems.plumbing_liquids.skills", "_held", "house_sim.tasks.skills", "held_items"),
    ("house_sim.systems.plumbing_liquids.skills", "_stand", "house_sim.tasks.skills", "_stand"),
    ("house_sim.systems.tools_vehicles.skills", "_err", "house_sim.tasks.skills", "plan_error"),
    ("house_sim.systems.tools_vehicles.skills", "_held", "house_sim.tasks.skills", "held_items"),
)


class FakeWorld:
    """Just the attributes the helpers read: .s (the state) and, when given, .phys_scratch."""

    def __init__(self, state=None, **attrs):
        self.s = state if state is not None else {}
        self.__dict__.update(attrs)


class NumTests(unittest.TestCase):
    def assert_float(self, got, want):
        self.assertIs(type(got), float)
        self.assertEqual(got, want)

    def test_none_and_bools_give_the_default(self):
        for value in (None, True, False):
            with self.subTest(value=value):
                self.assert_float(util.num(value), 0.0)
                self.assert_float(util.num(value, 5), 5.0)

    def test_values_float_rejects_give_the_default(self):
        for value in ("x", "", [], {}, object()):
            with self.subTest(value=value):
                self.assert_float(util.num(value), 0.0)
                self.assert_float(util.num(value, 2), 2.0)

    def test_nan_and_inf_pass_through(self):
        for default in (0.0, 5):
            self.assertTrue(math.isnan(util.num(float("nan"), default)))
            self.assert_float(util.num(float("inf"), default), math.inf)
            self.assert_float(util.num(-math.inf, default), -math.inf)

    def test_an_int_too_large_for_a_float_raises(self):
        with self.assertRaises(OverflowError):
            util.num(10 ** 400)
        with self.assertRaises(OverflowError):
            util.num(10 ** 400, 1.0)

    def test_numbers_and_numeric_strings_become_floats(self):
        for value, want in ((3, 3.0), (0, 0.0), (-2, -2.0), (2.5, 2.5), ("1.5", 1.5)):
            with self.subTest(value=value):
                self.assert_float(util.num(value), want)
                self.assert_float(util.num(value, 9), want)


class TimeTests(unittest.TestCase):
    def test_time_s_reads_the_state_as_a_float(self):
        got = util.time_s(FakeWorld({"time_s": 90}))
        self.assertIs(type(got), float)
        self.assertEqual(got, 90.0)

    def test_no_time_is_zero(self):
        self.assertEqual(util.time_s(FakeWorld({})), 0.0)


class RobotActingTests(unittest.TestCase):
    def test_only_the_action_phase_counts(self):
        self.assertIs(util.robot_acting(FakeWorld(phys_scratch={"phase": "action"})), True)
        for scratch in ({"phase": "settle"}, {"phase": None}, {}, None):
            with self.subTest(scratch=scratch):
                self.assertIs(util.robot_acting(FakeWorld(phys_scratch=scratch)), False)

    def test_a_world_without_phys_scratch_is_not_acting(self):
        self.assertIs(util.robot_acting(FakeWorld()), False)


class GeometricTests(unittest.TestCase):
    def test_a_view_dict_means_geometric(self):
        self.assertIs(util.geometric({"robot": {"view": {}}}), True)
        self.assertIs(util.geometric({"robot": {"view": {"x": 1}}}), True)

    def test_room_mode_and_a_state_without_a_robot(self):
        for state in ({}, {"robot": None}, {"robot": {}}, {"robot": {"view": None}}, {"robot": {"view": [1]}}):
            with self.subTest(state=state):
                self.assertIs(util.geometric(state), False)


class IndexReadsTests(unittest.TestCase):
    def test_the_decorator_sets_a_tuple_and_returns_the_function(self):
        def pred(rec):
            return rec

        out = util.index_reads("kind", "props")(pred)
        self.assertIs(out, pred)
        self.assertIs(type(pred.reads), tuple)
        self.assertEqual(pred.reads, ("kind", "props"))

    def test_no_fields_is_an_empty_tuple(self):
        @util.index_reads()
        def pred(rec):
            return rec

        self.assertEqual(pred.reads, ())


class SubjectEntityTests(unittest.TestCase):
    REC = {"type": "kettle"}
    STATE = {"entities": {"e1": REC}}

    def test_an_entity_subject_gives_its_record(self):
        self.assertIs(util.subject_entity(self.STATE, Subject("entity", "e1")), self.REC)

    def test_a_subject_of_another_kind_gives_none_even_for_an_entity_id(self):
        for kind in ("room", "person", "pet", "event", "house", "request", "word"):
            with self.subTest(kind=kind):
                self.assertIsNone(util.subject_entity(self.STATE, Subject(kind, "e1")))

    def test_no_subject_no_id_or_an_unknown_id_gives_none(self):
        self.assertIsNone(util.subject_entity(self.STATE, None))
        self.assertIsNone(util.subject_entity(self.STATE, Subject("entity", None)))
        self.assertIsNone(util.subject_entity(self.STATE, Subject("entity", "")))
        self.assertIsNone(util.subject_entity(self.STATE, Subject("entity", "e2")))
        self.assertIsNone(util.subject_entity({}, Subject("entity", "e1")))
        self.assertIsNone(util.subject_entity({"entities": None}, Subject("entity", "e1")))


class FiniteNumTests(unittest.TestCase):
    def test_numbers_bools_and_numeric_strings_become_floats(self):
        for value, want in ((3, 3.0), (2.5, 2.5), ("1.5", 1.5), (True, 1.0), (False, 0.0)):
            with self.subTest(value=value):
                got = util.finite_num(value)
                self.assertIs(type(got), float)
                self.assertEqual(got, want)

    def test_none_rejected_values_nan_and_inf_give_the_default_as_given(self):
        for value in (None, "x", [], float("nan"), math.inf, -math.inf):
            with self.subTest(value=value):
                self.assertEqual(util.finite_num(value), 0.0)
                self.assertIs(type(util.finite_num(value, 5)), int)
                self.assertIsNone(util.finite_num(value, None))

    def test_an_int_too_large_for_a_float_raises(self):
        with self.assertRaises(OverflowError):
            util.finite_num(10 ** 400)


class SmallHelperTests(unittest.TestCase):
    def test_state_time_s(self):
        self.assertIs(type(util.state_time_s({"time_s": 7})), float)
        self.assertEqual(util.state_time_s({"time_s": 7}), 7.0)
        self.assertEqual(util.state_time_s({}), 0.0)

    def test_entity_record_is_the_record_or_an_empty_dict(self):
        rec = {"type": "cup"}
        self.assertIs(util.entity_record({"entities": {"e1": rec}}, "e1"), rec)
        for state in ({"entities": {"e1": rec}}, {"entities": None}, {}):
            with self.subTest(state=state):
                self.assertEqual(util.entity_record(state, "e2"), {})

    def test_is_number_takes_ints_and_floats_never_bools(self):
        for value in (0, -3, 2.5, math.inf):
            self.assertIs(util.is_number(value), True)
        for value in (True, False, None, "1", [1]):
            self.assertIs(util.is_number(value), False)

    def test_realistic_reads_the_context_flag_as_a_bool(self):
        self.assertIs(util.realistic(None), False)
        self.assertIs(util.realistic(SimpleNamespace()), False)
        self.assertIs(util.realistic(SimpleNamespace(realistic=1)), True)
        self.assertIs(util.realistic(SimpleNamespace(realistic=0)), False)

    def test_clamp_and_rnd(self):
        self.assertEqual((util.clamp(5, 0, 1), util.clamp(-1, 0, 1), util.clamp(0.5, 0, 1)), (1, 0, 0.5))
        self.assertEqual(util.rnd(1.23456), 1.235)
        self.assertIs(type(util.rnd("2", 0)), float)

    def test_people_in_and_is_outdoor(self):
        state = {"people": {"p2": {"location": "kitchen"}, "p1": {"location": "kitchen"}, "p3": {"location": "hall"}},
                 "rooms": {"yard": {"outdoor": True}, "hall": {}, "attic": None}}
        self.assertEqual(util.people_in(state, "kitchen"), ["p1", "p2"])
        self.assertEqual(util.people_in({}, "kitchen"), [])
        self.assertIs(util.is_outdoor(state, "yard"), True)
        for rid in ("hall", "attic", "nowhere"):
            self.assertIs(util.is_outdoor(state, rid), False)


class SetupHelperTests(unittest.TestCase):
    class Placer:
        def __init__(self, found):
            self.found, self.calls = found, []

        def find(self, type_name, room=None, where=None):
            self.calls.append((type_name, room, where))
            return list(self.found)

        def state(self):
            return {"built": True}

    def test_first_found_or_none(self):
        self.assertEqual(util.placer_first(self.Placer(["a", "b"]), "cup", "kitchen"), "a")
        self.assertIsNone(util.placer_first(self.Placer([]), "cup", "kitchen"))
        ctx = SimpleNamespace(placer=self.Placer(["c"]))
        self.assertEqual(util.setup_first(ctx, "cup", where="sink"), "c")
        self.assertEqual(ctx.placer.calls, [("cup", None, "sink")])
        self.assertIsNone(util.setup_first(SimpleNamespace(placer=self.Placer([])), "cup"))

    def test_setup_state_is_the_placers_state(self):
        self.assertEqual(util.setup_state(SimpleNamespace(placer=self.Placer([]))), {"built": True})


class TaskHelperTests(unittest.TestCase):
    def test_plan_error_has_no_category(self):
        from house_sim.tasks.runner import PlanError
        from house_sim.tasks.skills import plan_error
        error = plan_error("no route")
        self.assertIs(type(error), PlanError)
        self.assertEqual(str(error), "no route")
        self.assertFalse(hasattr(error, "category"))

    def test_held_items_lists_each_held_item_once(self):
        from house_sim.tasks.skills import held_items
        for hands, want in (({"left": "a", "right": "a"}, ["a"]), ({"left": None, "right": "b"}, ["b"]),
                            ({"left": "a", "right": "b"}, ["a", "b"]), ({}, [])):
            with self.subTest(hands=hands):
                self.assertEqual(held_items(SimpleNamespace(state={"robot": {"hands": hands}})), want)


class BindingTests(unittest.TestCase):
    def test_each_domain_name_is_the_util_function(self):
        load_domains()
        self.assertEqual(len(BINDINGS), 73)
        for module, name, helper in BINDINGS:
            with self.subTest(module=module, name=name):
                self.assertIs(getattr(importlib.import_module(module), name), getattr(util, helper))

    def test_each_task_layer_name_and_forwarding_wrapper_is_the_shared_function(self):
        load_domains()
        self.assertEqual(len(OTHER_BINDINGS), 15)
        for module, name, target, function in OTHER_BINDINGS:
            with self.subTest(module=module, name=name):
                self.assertIs(getattr(importlib.import_module(module), name),
                              getattr(importlib.import_module(target), function))


if __name__ == "__main__":
    unittest.main()
