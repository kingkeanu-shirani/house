"""tools/benchmark.py: the CPU benchmark runs its tiny workload end to end (one episode per process, warm-up excluded,
the traced run apart, every child in a throwaway home with the case's fixed nonce and without the shell's speed
switches) and writes the documented schema; --compare reads it back and notes every difference that changes what the
numbers mean. No timing is asserted."""
import copy
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "tools" / "benchmark.py"
_SPEC = importlib.util.spec_from_file_location("benchmark_under_test", str(TOOL))
bench = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(bench)

STATS = {"mean", "median", "p90", "p99", "max"}
PEAKS = {"peak_rss_bytes", "peak_rss_before_steps_bytes", "peak_traced_bytes", "peak_traced_steps_bytes"}


class StatsTests(unittest.TestCase):
    def test_percentiles_and_rates(self):
        runs = [{"step_wall_s": [0.001 * i for i in range(1, 101)], "step_cpu_s": [0.002] * 100, "sim_time_s": 50.0,
                 "peak_rss_bytes": 7, "peak_rss_before_steps_bytes": 5}]
        out = bench.summarise(runs, [{"peak_traced_bytes": 3, "peak_traced_steps_bytes": 2}])
        self.assertEqual(out["steps"], 100)
        self.assertAlmostEqual(out["step_wall_ms"]["mean"], 50.5)
        self.assertAlmostEqual(out["step_wall_ms"]["median"], 50.5)
        self.assertAlmostEqual(out["step_wall_ms"]["p90"], 90.1)
        self.assertAlmostEqual(out["step_wall_ms"]["p99"], 99.01)
        self.assertAlmostEqual(out["step_wall_ms"]["max"], 100.0)
        self.assertAlmostEqual(out["steps_per_cpu_s"], 500.0)
        self.assertAlmostEqual(out["steps_per_s"], round(100 / 5.05, 3))
        self.assertEqual({k: out[k] for k in PEAKS}, {"peak_rss_bytes": 7, "peak_rss_before_steps_bytes": 5,
                                                      "peak_traced_bytes": 3, "peak_traced_steps_bytes": 2})
        skewed = bench.stats_ms([0.001, 0.002, 0.009])
        self.assertEqual((skewed["mean"], skewed["median"]), (4.0, 2.0))
        self.assertEqual(bench.stats_ms([0.004])["p99"], 4.0)
        self.assertIsNone(bench.stats_ms([]))


def run_default_case(name, **changes):
    """Run one case of the default workload in a child process, as the benchmark does: (case, data, error)."""
    from house_sim.eval.run import load_specs
    case = dict(next(c for c in bench.workload_cases("default") if c["name"] == name), **changes)
    record = next(r for r in load_specs() if r["catalog_id"] == case["catalog_id"])
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp) / "home"
        home.mkdir()
        case_file, out_file = Path(tmp) / "case.json", Path(tmp) / "out.json"
        case_file.write_text(json.dumps(dict(case, record=record)), encoding="utf-8")
        env, _ = bench.child_env(home)
        data, error = bench.run_child(case_file, out_file, False, env)
    return case, data, error


class ZeroStepEpisodeTests(unittest.TestCase):
    def test_an_episode_ended_before_any_step_still_reports_the_harness_nonce(self):
        # no harness step is taken (a random agent's first pick may be "done"; here the cap says so, whatever the wording
        # its draws are seeded with); the nonce must come from the harness's first observation, not from a step
        case, data, error = run_default_case("T-92f2736b7f949c-01/random", max_steps=0)
        self.assertIsNone(error)
        self.assertEqual((data["steps"], data["timed_steps"]), (0, 0))
        self.assertEqual(data["nonce"], case["nonce"])


class RestoredOracleCaseTests(unittest.TestCase):
    def test_the_cleaning_oracle_succeeds_without_diverging_from_its_plan(self):
        # T-442191e0145b6b-01's reference named a thing the robot had not seen, so the harness refused it and the
        # oracle diverged from step 3; 71536f0 swapped the case out of the default workload, and it is back now that
        # the task runner brings a thing into view before naming it (tests/test_perceive_before_naming.py)
        _, data, error = run_default_case("T-442191e0145b6b-01/oracle")
        self.assertIsNone(error)
        self.assertTrue(data["success"])
        self.assertEqual(data["agent_info"], {"shadow_success": True, "divergences": [], "plan_error": None})


class MachineAndEnvironmentTests(unittest.TestCase):
    def test_speed_switches_and_python_variables_are_cleared_unless_kept(self):
        shell = {"HOUSE_SIM_STRICT": "1", "PYTHONTRACEMALLOC": "1", "PYTHONDEVMODE": "1", "HOUSE_AI_SECRET": "x"}
        with mock.patch.dict(os.environ, shell):
            env, cleared = bench.child_env(Path("h"))
            kept, _ = bench.child_env(Path("h"), keep=["HOUSE_SIM_STRICT", "HOUSE_AI_SECRET"])
        for name in shell:
            self.assertNotIn(name, env)
            self.assertIn(name, cleared)
        self.assertEqual(kept["HOUSE_SIM_STRICT"], "1")
        self.assertNotIn("HOUSE_AI_SECRET", kept)          # never passed on, even when asked
        self.assertEqual((env["HOME"], env["USERPROFILE"], env["HOUSE_SIM_RUN_CACHE"], env["PYTHONHASHSEED"]),
                         ("h", "h", "0", "0"))

    @unittest.skipUnless(os.path.exists("/proc/self/status"), "Linux /proc only")
    def test_linux_peak_memory_is_this_images_vmhwm_in_bytes(self):
        def hwm():
            line = next(x for x in Path("/proc/self/status").read_text().splitlines() if x.startswith("VmHWM:"))
            return int(line.split()[1]) * 1024
        before = hwm()
        value, source = bench.peak_rss()
        self.assertIn("VmHWM", source)
        self.assertTrue(before <= value <= hwm(), (before, value))

    def test_arm64_cpuinfo_names_the_cpu_by_its_ids(self):
        graviton = ("processor\t: 0\nBogoMIPS\t: 243.75\nCPU implementer\t: 0x41\nCPU part\t: 0xd0c\n\n"
                    "processor\t: 1\nCPU implementer\t: 0x41\nCPU part\t: 0xd0c\n")
        self.assertEqual(bench.cpuinfo_model(graviton), "CPU implementer : 0x41; CPU part : 0xd0c")
        self.assertEqual(bench.cpuinfo_model("CPU part\t: 0x1\nmodel name\t: AMD  Ryzen 9\n"), "AMD Ryzen 9")
        self.assertIsNone(bench.cpuinfo_model("processor\t: 0\n"))


class TinyRunTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.home = Path(cls.tmp.name) / "parent_home"       # the tool's own home: its children must not get it
        cls.home.mkdir()
        cls.out = Path(cls.tmp.name) / "tiny.json"
        env = dict(os.environ, HOME=str(cls.home), USERPROFILE=str(cls.home), HOUSE_SIM_STRICT="1")
        cls.proc = subprocess.run([sys.executable, str(TOOL), "--workload", "tiny", "--repeats", "2", "--warmup", "1",
                                   "--label", "unit test", "--out", str(cls.out)], cwd=str(ROOT), env=env,
                                  capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1800)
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
        for key in ("os", "platform", "cpu_model", "logical_cpus", "usable_cpus", "cpu_quota", "python", "clocks"):
            self.assertIn(key, doc["machine"])
        self.assertGreater(doc["machine"]["clocks"]["process_time_tick_s"], 0)
        for key in ("commit", "dirty", "changes", "code_fingerprint", "harness_fingerprint", "tool_fingerprint"):
            self.assertIn(key, doc["code"])
        self.assertEqual(doc["code"]["changed_during_run"], [])
        protocol = doc["protocol"]
        self.assertEqual((protocol["workload"], protocol["repeats"], protocol["warmup"]), ("tiny", 2, 1))
        self.assertEqual(protocol["child_env"]["HOUSE_SIM_RUN_CACHE"], "0")
        # the shell's HOUSE_SIM_STRICT=1 (2.5x slower steps) did not reach the episodes, and the file says so
        self.assertNotIn("HOUSE_SIM_STRICT", protocol["child_env"])
        self.assertIn("HOUSE_SIM_STRICT", protocol["cleared_env"])
        self.assertEqual(len(protocol["workload_digest"]), 64)
        self.assertEqual([c["agent"] for c in protocol["cases"]], ["oracle", "random"])
        summary = doc["summary"]
        self.assertEqual(summary["runs"], 4)
        self.assertEqual(set(summary["step_wall_ms"]), STATS)
        self.assertEqual(set(summary["step_cpu_ms"]), STATS)
        for key in ("steps_per_s", "steps_per_cpu_s"):
            self.assertGreater(summary[key] or 0, 0, key)
        self.assertNotIn("peak_rss_bytes", summary)        # no pooled max: it was always the oracle's planning copy
        peaks = summary["peak_memory"]
        self.assertIn("shadow", peaks["measures"])
        for agent in ("random", "oracle"):
            self.assertEqual(set(peaks[agent]), PEAKS)
            for key in PEAKS:
                self.assertGreater(peaks[agent][key] or 0, 0, (agent, key))
        self.assertEqual(peaks["random"]["peak_rss_bytes"],
                         max(r["peak_rss_bytes"] for c in doc["cases"] if c["agent"] == "random" for r in c["runs"]))
        self.assertEqual(list(self.home.iterdir()), [])     # nothing wrote to the tool's own home

    def test_cases_are_deterministic_and_time_only_the_harness_steps(self):
        steps = 0
        for case in self.doc["cases"]:
            self.assertTrue(case["consistent"], case["name"])
            # each run checked its home (the throwaway one, not the tool's) and the harness env's nonce
            self.assertEqual(case["errors"], [])
            nonce = hashlib.sha256("house-bench:{}:0".format(case["catalog_id"]).encode("utf-8")).hexdigest()[:32]
            self.assertEqual(case["nonce"], nonce)
            self.assertEqual((len(case["runs"]), len(case["warmup_runs"]), len(case["traced_runs"])), (2, 1, 1))
            # the oracle's shadow planning run is not timed: exactly the harness episode's steps are
            self.assertEqual(case["outcome"]["timed_steps"], case["outcome"]["steps"])
            self.assertLessEqual(case["outcome"]["steps"], 5)
            for run in case["runs"]:
                self.assertEqual(run["spec_hash"], case["spec_hash"])
                self.assertEqual(len(run["step_wall_s"]), run["steps"])
                self.assertEqual(len(run["step_cpu_s"]), run["steps"])
                self.assertTrue(0 < run["peak_rss_before_steps_bytes"] <= run["peak_rss_bytes"], run)
            self.assertNotIn("step_wall_s", case["warmup_runs"][0])
            traced = case["traced_runs"][0]
            self.assertTrue(0 < traced["peak_traced_steps_bytes"] <= traced["peak_traced_bytes"], traced)
            self.assertIs(traced["traced_from_startup"], True)     # imports and interpreter start-up counted too
            steps += case["summary"]["steps"]
        self.assertEqual(steps, self.doc["summary"]["steps"])
        oracle = self.doc["cases"][0]
        self.assertEqual(oracle["outcome"]["steps"], 5)     # the oracle runs into the 5-step cap
        self.assertIn("divergences", oracle["agent_info"])

    def test_compare_prints_one_column_per_file(self):
        proc = subprocess.run([sys.executable, str(TOOL), "--compare", str(self.out), str(self.out)], cwd=str(ROOT),
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        rows = {line.split("  ")[0]: line for line in proc.stdout.splitlines()}
        self.assertIn("steps per s", rows)
        self.assertIn("1.00x", rows["speed vs first"])
        self.assertEqual(rows["file"].split()[1:], ["tiny.json", "tiny.json"])
        self.assertIn("case T-442191e0145b6b-01/oracle", rows)
        self.assertNotIn("differ in", proc.stdout)

    def test_compare_notes_every_difference_that_changes_the_numbers(self):
        other = copy.deepcopy(self.doc)
        other["protocol"]["workload_digest"] = "0" * 64
        other["protocol"]["child_env"]["HOUSE_SIM_STRICT"] = "1"
        other["code"]["harness_fingerprint"] = "edited harness"
        other["code"]["changed_during_run"] = ["code_fingerprint"]
        other["machine"]["python"] = "2.7.18"     # a version no runner has (one CI job runs on 3.9)
        other["cases"][1]["outcome"]["steps"] += 1
        path = Path(self.tmp.name) / "other.json"
        path.write_text(json.dumps(other), encoding="utf-8")
        lines = []
        notes = bench.compare([str(self.out), str(path)], emit=lines.append)
        for needle in ("differ in workload_digest", "differ in child_env", "differ in harness_fingerprint",
                       "different Pythons", "case T-442191e0145b6b-01/random ends differently",
                       "other.json: the code changed during the run", "oracle did not succeed"):
            self.assertTrue(any(needle in n for n in notes), (needle, notes))
        self.assertTrue(any(line.startswith("case T-442191e0145b6b-01/oracle") and "5 step_budget" in line
                            for line in lines), lines)
        same = bench.compare([str(self.out), str(self.out)], emit=lambda line: None)
        self.assertEqual([n for n in same if "differ" in n or "Pythons" in n or "ends differently" in n], [])

    def test_failed_runs_keep_the_workload_and_a_code_change_invalidates_the_run(self):
        fingerprints = iter(["at the start", "at the end"])
        with mock.patch.object(bench, "run_child", lambda *args: (None, "timed out after 1800 s")), \
                mock.patch("house_sim.audit.fingerprint", lambda *args, **kwargs: next(fingerprints)):
            doc = bench.run_benchmark("tiny", 1, 0, emit=lambda line: None)
        # the workload is the specs and the cases, not what the runs returned
        self.assertEqual(doc["protocol"]["workload_digest"], self.doc["protocol"]["workload_digest"])
        self.assertEqual(doc["code"]["changed_during_run"], ["code_fingerprint"])
        self.assertFalse(doc["complete"])


if __name__ == "__main__":
    unittest.main()
