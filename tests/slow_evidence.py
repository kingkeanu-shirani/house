"""The slow half of tests/test_evidence.py: the cheats and honest alternatives of the specs whose episodes run for days
(docs/CONVENTIONS.md "The slow set")."""
import unittest

from tests import test_evidence


class SlowEpisodeTests(test_evidence.EpisodeTests):
    cheats, honest = test_evidence.SLOW_CHEATS, test_evidence.SLOW_HONEST


if __name__ == "__main__":
    unittest.main()
