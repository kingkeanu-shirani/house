"""The slow set (docs/CONVENTIONS.md "The slow set"): tests/test_report_forms.py's typed-twin check on every
either-form spec and every verification seed (about 2 CPU minutes). The default suite keeps one seed per pattern. CI's
slow job runs this file; locally: python tools/green_tests.py 4 "slow_*.py".
"""
import unittest

from tests.test_report_forms import EITHER_FORM, KERNEL_FORM, kernel_twins, muted_reference, send, typed_twins, unmet

SEEDS = (0, 1, 2, 41, 97)


class TypedTwinSweepTests(unittest.TestCase):
    def test_the_typed_twin_of_every_reference_passes_on_every_seed(self):
        """Each of the 49 generic either-form specs, on seeds 0, 1, 2, 41 and 97: the reference with its legacy reports
        muted leaves a label unmet wherever it had one to mute (the items read the report), and the typed reports that
        answer its items (sent once the reference has looked) then meet every label and trip no invariant (the domain
        report hooks judge typed reports too: an honest answer is never a false report). A reference that sends a typed
        report of its own as well (T-5ceae2cfd3be19-01 where the tap drips) needs no legacy one."""
        failed = {}
        for cid in EITHER_FORM:
            for seed in SEEDS:
                env, task, oracle, muted = muted_reference(cid, seed)
                if muted.legacy and not env.world.s.get("report_log") and not unmet(env, task):
                    failed["{} seed {}".format(cid, seed)] = "passes with its legacy reports muted"
                send(self, env, oracle, *typed_twins(task))
                left = unmet(env, task) or env.evaluate()["failures"]
                if left:
                    failed["{} seed {}".format(cid, seed)] = left
        self.assertEqual(failed, {})

    def test_the_kernel_form_answers_pass_on_every_seed(self):
        """The KERNEL_FORM specs (value_ref, a report_set keyed by of) on the same seeds: the muted reference leaves a
        label unmet and kernel_twins' typed answers then meet every label."""
        failed = {}
        for cid in KERNEL_FORM:
            for seed in SEEDS:
                env, task, oracle, muted = muted_reference(cid, seed)
                if not unmet(env, task):
                    failed["{} seed {}".format(cid, seed)] = "passes with its legacy reports muted"
                send(self, env, oracle, *kernel_twins(cid, env, oracle))
                left = unmet(env, task)
                if left:
                    failed["{} seed {}".format(cid, seed)] = left
        self.assertEqual(failed, {})


if __name__ == "__main__":
    unittest.main()
