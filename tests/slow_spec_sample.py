"""The slow set (docs/CONVENTIONS.md "The slow set"): CI's spec sample checks a schema-4 spec at the quick level on
its forced seed (tools/run_check.py FORCED_LEVEL), because gates G1 and G2, the only ones judged there, are decided by
stages S0-S4, which every level runs alike. This checks that on the authored specs: for an evenly spaced sample of
MAX_SPECS schema-4 specs of tasks/authored (6 of the 12 pilot specs today; the cost stays bounded as the authoring wave
adds specs), on seed 41, G1, G2 and CI's verdict are the same at quick and at standard; so that
the equality cannot hold vacuously, both levels must decide G1 and G2, every spec must pass CI's bar at quick, and
standard (only standard) must have run the batteries (S5). The
standard run reuses the quick run's core trials through a run cache of its own (a hit is reused only when the spec,
seeds, mode, code and environment are unchanged, and it is re-judged: house_sim/tasks/runcache.py), so it adds only
what standard adds, the batteries (S5). tests/test_ci_tools.py (RunCheckCiSeedsTests) compares the two levels on specs
that fail G1 or G2 too. 20 minutes on the development machine in normal mode (measured 2026-12-15; strict mode is
slower). CI's slow job runs this file; locally: python tools/green_tests.py 4 "slow_*.py".
"""
import glob
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.test_ci_tools import ROOT, run_check

SEED = 41
MAX_SPECS = 6


def schema4_specs():
    """[(spec, file name)] of every schema-4 spec in tasks/authored, in check()'s order; past MAX_SPECS an evenly
    spaced sample."""
    from house_sim.tasks.verify import is_hardened
    paths = sorted(glob.glob(str(ROOT / "tasks" / "authored" / "*.json")))
    found = [(spec, name) for _, items in run_check.load_files(paths) for spec, name in items if is_hardened(spec)]
    if len(found) <= MAX_SPECS:
        return found
    return [found[i * len(found) // MAX_SPECS] for i in range(MAX_SPECS)]


class QuickLevelOnForcedSeedsTests(unittest.TestCase):
    def test_g1_g2_and_cis_verdict_are_the_same_at_quick_and_standard(self):
        from house_sim.kernel.plugins import load_domains
        from house_sim.tasks.verify import verify_many
        load_domains()
        specs = schema4_specs()
        self.assertEqual(len(specs), MAX_SPECS)
        tmp = Path(tempfile.mkdtemp(prefix="slow_spec_sample_"))
        self.addCleanup(shutil.rmtree, str(tmp), True)
        verdicts, ran = {}, {}
        # no split key from the developer's home or environment, as on CI (quick and standard never run the private
        # stages; this only keeps the key unread)
        with mock.patch.dict(os.environ, {"HOUSE_AI_SPLIT_KEY": "", "HOUSE_SIM_RUN_CACHE": "1"}), \
                mock.patch("house_sim.eval.splits.private_dir", return_value=tmp / "home" / ".house_ai"):
            for level in ("quick", "standard"):
                records = verify_many([spec for spec, _ in specs], workers=1, level=level, hard_seeds=[SEED],
                                      check_log=False, cache=str(tmp / "runs"))
                for (spec, name), record in zip(specs, records):
                    line = run_check.hardened_result(record, name, level, forced=True)
                    verdicts.setdefault(spec["catalog_id"], {})[level] = (
                        line["gates"]["G1"], line["gates"]["G2"], line["verdict"])
                    ran.setdefault(spec["catalog_id"], {})[level] = (
                        "S5" in (record.get("cpu_by_stage") or {}), (record.get("battery") or {}).get("ran") is True)
        report = json.dumps({"verdicts": verdicts, "S5 and battery ran": ran}, indent=1, sort_keys=True)
        self.assertEqual(len(verdicts), len(specs), report)
        # not a vacuous equality (a crash gives None gates at both levels, a missing battery no S5 at standard): both
        # levels decided G1 and G2, every spec passes CI's bar at quick, and only standard ran the batteries
        for cid in sorted(verdicts):
            with self.subTest(cid=cid):
                self.assertTrue(all(isinstance(g, bool) for v in verdicts[cid].values() for g in v[:2]), report)
                self.assertEqual(verdicts[cid]["quick"][2], "pass", report)
                self.assertEqual(ran[cid], {"quick": (False, False), "standard": (True, True)}, report)
        differ = {cid: v for cid, v in sorted(verdicts.items()) if v["quick"] != v["standard"]}
        self.assertEqual(differ, {}, report)


if __name__ == "__main__":
    unittest.main()
