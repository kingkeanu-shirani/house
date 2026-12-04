"""kernel/util.py (docs/KERNEL_API.md "Shared helpers"): each helper's docstring contract, and that every domain name
that used to hold a copy is now the util function itself. Plain dicts and small fakes only; no house is built."""
import importlib
import math
import unittest

from house_sim.kernel import util
from house_sim.kernel.dialogue import Subject
from house_sim.kernel.plugins import load_domains

# (module, the name it binds, the util function): every '+from ...kernel.util import' line of the helper commits.
BINDINGS = (
    ("house_sim.systems.admin_inventory.common", "reads", "index_reads"),
    ("house_sim.systems.admin_inventory.routes", "_entity", "subject_entity"),
    ("house_sim.systems.appliances_cooking.common", "num", "num"),
    ("house_sim.systems.appliances_cooking.common", "now", "time_s"),
    ("house_sim.systems.appliances_cooking.routes", "_entity", "subject_entity"),
    ("house_sim.systems.cleaning.routes", "_entity", "subject_entity"),
    ("house_sim.systems.cleaning.state", "robot_acting", "robot_acting"),
    ("house_sim.systems.cleaning.state", "now", "time_s"),
    ("house_sim.systems.climate.common", "geometric", "geometric"),
    ("house_sim.systems.climate.common", "index_reads", "index_reads"),
    ("house_sim.systems.climate.common", "robot_acting", "robot_acting"),
    ("house_sim.systems.climate.routes", "_entity", "subject_entity"),
    ("house_sim.systems.electrical.common", "num", "num"),
    ("house_sim.systems.electrical.common", "robot_acting", "robot_acting"),
    ("house_sim.systems.electrical.sightlines", "geometric", "geometric"),
    ("house_sim.systems.mechanisms.common", "geometric", "geometric"),
    ("house_sim.systems.mechanisms.common", "num", "num"),
    ("house_sim.systems.mechanisms.common", "robot_acting", "robot_acting"),
    ("house_sim.systems.navigation_robot.common", "geometric", "geometric"),
    ("house_sim.systems.navigation_robot.common", "index_reads", "index_reads"),
    ("house_sim.systems.navigation_robot.common", "num", "num"),
    ("house_sim.systems.outdoor_plants.common", "index_reads", "index_reads"),
    ("house_sim.systems.outdoor_plants.common", "robot_acting", "robot_acting"),
    ("house_sim.systems.pets.common", "geometric", "geometric"),
    ("house_sim.systems.pets.common", "index_reads", "index_reads"),
    ("house_sim.systems.pets.common", "robot_acting", "robot_acting"),
    ("house_sim.systems.plumbing_liquids.common", "num", "num"),
    ("house_sim.systems.plumbing_liquids.common", "now", "time_s"),
    ("house_sim.systems.safety.common", "index_reads", "index_reads"),
    ("house_sim.systems.textiles_laundry.model", "now", "time_s"),
    ("house_sim.systems.textiles_laundry.routes", "_entity", "subject_entity"),
    ("house_sim.systems.tools_vehicles.common", "index_reads", "index_reads"),
    ("house_sim.systems.tools_vehicles.common", "robot_acting", "robot_acting"),
    ("house_sim.systems.tools_vehicles.common", "now", "time_s"),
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


class BindingTests(unittest.TestCase):
    def test_each_domain_name_is_the_util_function(self):
        load_domains()
        self.assertEqual(len(BINDINGS), 34)
        for module, name, helper in BINDINGS:
            with self.subTest(module=module, name=name):
                self.assertIs(getattr(importlib.import_module(module), name), getattr(util, helper))


if __name__ == "__main__":
    unittest.main()
