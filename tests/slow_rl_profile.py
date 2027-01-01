"""The slow set (docs/CONVENTIONS.md "The slow set"): the reference check of tests/test_rl_profile.py on two plans of 19 and
31 steps, one of them a multi-step repair."""
import unittest

from tests import test_rl_profile as T


class ReferencesStayReachable(T.TestReferencesStayReachable):
    IDS = ("T-ad17030a2c3223-01", "A-601417cc8c5d4d-01")


def load_tests(loader, tests, pattern):
    return unittest.TestSuite([ReferencesStayReachable(
        "test_a_model_that_uses_only_what_it_was_shown_replays_the_reference")])
