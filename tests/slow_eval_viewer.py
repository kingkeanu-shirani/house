"""The slow set (docs/CONVENTIONS.md "The slow set"): the viewer tests of tests/test_eval_viewer.py that verify or
judge an episode's spec, on a schema-4 spec. verify_spec=True then runs the hardened pipeline at the full level (about
15 CPU minutes): the only test that verifies an authored schema-4 spec at that level. CI's slow job runs this file;
locally: python tools/green_tests.py 4 "slow_*.py".
"""
import unittest

from tests import test_eval_viewer as T

KEPT = ("test_harness_log_and_episode_record", "test_real_harness_episode", "test_a_page_gives_the_harness_verdict")


class ViewerTests(T.ViewerTests):
    HARDENED = True


def load_tests(loader, tests, pattern):
    return unittest.TestSuite(ViewerTests(name) for name in KEPT)
