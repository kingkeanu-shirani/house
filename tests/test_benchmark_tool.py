"""tools/benchmark.py: the CPU benchmark runs its tiny workload end to end (one episode per process, warm-up excluded,
the traced run apart) and writes the documented schema; --compare reads it back. No timing is asserted."""
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "tools" / "benchmark.py"
_SPEC = importlib.util.spec_from_file_location("benchmark_under_test", str(TOOL))
bench = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(bench)

STATS = {"mean", "median", "p90", "p99", "max"}


class StatsTests(unittest.TestCase):
    def test_percentiles_and_rates(self):
        runs = [{"step_wall_s": [0.001 * i for i in range(1, 101)], "step_cpu_s": [0.002] * 100, "sim_time_s": 50.0,
                 "peak_rss_bytes": 7}]
        out = bench.summarise(runs, [{"peak_traced_bytes": 3}])
        self.assertEqual(out["steps"], 100)
        self.assertAlmostEqual(out["step_wall_ms"]["median"], 50.5)
        self.assertAlmostEqual(out["step_wall_ms"]["p90"], 90.1)
        self.assertAlmostEqual(out["step_wall_ms"]["max"], 100.0)
        self.assertAlmostEqual(out["steps_per_cpu_s"], 500.0)
        self.assertAlmostEqual(out["steps_per_s"], round(100 / 5.05, 3))
        self.assertEqual((out["peak_rss_bytes"], out["peak_traced_bytes"]), (7, 3))
        self.assertEqual(bench.stats_ms([0.004])["p99"], 4.0)
        self.assertIsNone(bench.stats_ms([]))


class TinyRunTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = Path(cls.tmp.name) / "tiny.json"
        cls.proc = subprocess.run([sys.executable, str(TOOL), "--workload", "tiny", "--repeats", "2", "--warmup", "1",
                                   "--label", "unit test", "--out", str(cls.out)], cwd=str(ROOT), capture_output=True,
                                  text=True, encoding="utf-8", errors="replace", timeout=1800)
        cls.doc = json.loads(cls.out.read_text(encoding="utf-8")) if cls.out.exists() else None

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_run_completes_and_writes_the_schema(self):
        self.assertEqual(self.proc.returncode, 0, self.proc.stderr[-3000:])
        doc = self.doc
        self.assertEqual(doc["format"], bench.FORMAT)
        self.assertTrue(doc["complete"])
        self.assertEqual(doc["label"], "unit test")
        for key in ("os", "platform", "cpu_model", "logical_cpus", "usable_cpus", "python", "clocks"):
            self.assertIn(key, doc["machine"])
        self.assertGreater(doc["machine"]["clocks"]["process_time_tick_s"], 0)
        for key in ("commit", "dirty", "changes", "code_fingerprint", "harness_fingerprint"):
            self.assertIn(key, doc["code"])
        protocol = doc["protocol"]
        self.assertEqual((protocol["workload"], protocol["repeats"], protocol["warmup"]), ("tiny", 2, 1))
        self.assertEqual(protocol["switches"]["HOUSE_SIM_RUN_CACHE"], "0")
        self.assertEqual(len(protocol["workload_digest"]), 64)
        self.assertEqual([c["agent"] for c in protocol["cases"]], ["oracle", "random"])
        summary = doc["summary"]
        self.assertEqual(summary["runs"], 4)
        self.assertEqual(set(summary["step_wall_ms"]), STATS)
        self.assertEqual(set(summary["step_cpu_ms"]), STATS)
        for key in ("steps_per_s", "steps_per_cpu_s", "peak_rss_bytes", "peak_traced_bytes"):
            self.assertGreater(summary[key] or 0, 0, key)

    def test_cases_are_deterministic_and_time_only_the_harness_steps(self):
        steps = 0
        for case in self.doc["cases"]:
            self.assertTrue(case["consistent"], case["name"])
            self.assertEqual(case["errors"], [])
            self.assertEqual((len(case["runs"]), len(case["warmup_runs"]), len(case["traced_runs"])), (2, 1, 1))
            # the oracle's shadow planning run is not timed: exactly the harness episode's steps are
            self.assertEqual(case["outcome"]["timed_steps"], case["outcome"]["steps"])
            self.assertLessEqual(case["outcome"]["steps"], 5)
            for run in case["runs"]:
                self.assertEqual(len(run["step_wall_s"]), run["steps"])
                self.assertEqual(len(run["step_cpu_s"]), run["steps"])
                self.assertGreater(run["peak_rss_bytes"], 0)
            self.assertNotIn("step_wall_s", case["warmup_runs"][0])
            self.assertGreater(case["traced_runs"][0]["peak_traced_bytes"], 0)
            steps += case["summary"]["steps"]
        self.assertEqual(steps, self.doc["summary"]["steps"])
        self.assertEqual(self.doc["cases"][0]["outcome"]["steps"], 5)     # the oracle runs into the 5-step cap

    def test_compare_prints_one_column_per_file(self):
        proc = subprocess.run([sys.executable, str(TOOL), "--compare", str(self.out), str(self.out)], cwd=str(ROOT),
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        rows = {line.split("  ")[0]: line for line in proc.stdout.splitlines()}
        self.assertIn("steps per s", rows)
        self.assertIn("1.00x", rows["speed vs first"])
        self.assertEqual(rows["file"].split()[1:], ["tiny.json", "tiny.json"])
        self.assertNotIn("differ in", proc.stdout)


if __name__ == "__main__":
    unittest.main()
