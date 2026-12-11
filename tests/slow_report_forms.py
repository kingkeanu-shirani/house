"""The slow set (docs/CONVENTIONS.md "The slow set"): tests/test_report_forms.py's typed-twin check on every
either-form spec and every verification seed (about 90 CPU seconds). The default suite keeps one seed per pattern. CI's
slow job runs this file; locally: python tools/green_tests.py 4 "slow_*.py".
"""
import unittest

from tests.test_report_forms import EITHER_FORM, muted_reference, send, typed_twins, unmet

SEEDS = (0, 1, 2, 41, 97)


class TypedTwinSweepTests(unittest.TestCase):
    def test_the_typed_twin_of_every_reference_passes_on_every_seed(self):
        """Each of the 31 either-form specs, on seeds 0, 1, 2, 41 and 97: the reference with its legacy reports muted,
        then the typed reports that answer its items (sent once the reference has looked), meets every label."""
        failed = {}
        for cid in EITHER_FORM:
            for seed in SEEDS:
                env, task, oracle, _ = muted_reference(cid, seed)
                send(self, env, oracle, *typed_twins(task))
                left = unmet(env, task)
                if left:
                    failed["{} seed {}".format(cid, seed)] = left
        self.assertEqual(failed, {})


if __name__ == "__main__":
    unittest.main()
