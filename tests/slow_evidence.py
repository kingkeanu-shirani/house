"""The slow half of tests/test_evidence.py (docs/CONVENTIONS.md "The slow set"): the cheats and honest alternatives of
every spec the default suite leaves out, several CPU minutes, a good part of it a garment that dries for a day and a half."""
import unittest

from tests import test_evidence


class SlowEpisodeTests(test_evidence.EpisodeTests):
    kept = staticmethod(lambda cid: cid not in test_evidence.FAST)


if __name__ == "__main__":
    unittest.main()
