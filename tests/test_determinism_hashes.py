"""tools/determinism_hashes.py: --compare names exactly the differing cases, a world case hashes the same in two
processes with different hash seeds, and its looks hash what the robot sees (two houses give two hashes); a harness
case hashes only the agent's own house (a house the harness steps beside it moves no hash) and restores its patches."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOL = os.path.join(ROOT, "tools", "determinism_hashes.py")
# one oracle harness case in its own process (the tool patches HouseEnv.step); "decoy": episode_end first builds and
# steps another realistic house, as a schema-4 spec's idle counterfactual and branch diffs do beside the agent's
HARNESS_CASE = """
import json, os, sys
sys.path[:0] = [os.getcwd(), os.path.join(os.getcwd(), "tools")]
import determinism_hashes
from house_sim.eval import run
from house_sim.kernel import engine
from house_sim.tasks.runner import build, make_env
step, start, end = engine.HouseEnv.step, run.episode_start, run.episode_end


def decoy_end(env, raw_spec, task, mode, seed=None):
    config, decoy_task, _ = build(raw_spec, seed)
    make_env(config, decoy_task, seed, perception="realistic").step("wait", seconds=60)
    return end(env, raw_spec, task, mode, seed)


if sys.argv[1] == "decoy":
    run.episode_end = decoy_end
out = determinism_hashes.episode(sys.argv[2], int(sys.argv[3]), "oracle")
print("@@" + json.dumps({"hashes": out, "restored": engine.HouseEnv.step is step and run.episode_start is start}))
"""


def child_env(home, **extra):
    # a throwaway home and no HOUSE_AI_* variable, as the tool gives its own cases: never the user's ~/.house_ai
    env = {k: v for k, v in os.environ.items() if not k.startswith("HOUSE_AI_")}
    env.update(HOME=home, USERPROFILE=home, PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1", **extra)
    return env


class DeterminismHashToolTests(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = home.name

    def run_tool(self, args, hash_seed="0"):
        env = child_env(self.home, PYTHONHASHSEED=hash_seed)
        return subprocess.run([sys.executable, TOOL] + args, cwd=ROOT, env=env, capture_output=True, text=True,
                              encoding="utf-8", errors="replace")

    def test_compare_names_only_the_cases_that_differ(self):
        with tempfile.TemporaryDirectory() as d:
            a, b = os.path.join(d, "a.json"), os.path.join(d, "b.json")
            for path, case in ((a, {"h": 1}), (b, {"h": 2})):
                with open(path, "w", encoding="utf-8") as f:
                    json.dump({"same": {"h": 0}, "moved": case}, f)
            p = self.run_tool(["--compare", a, b])
            self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
            self.assertIn("DIFF moved", p.stdout)
            self.assertNotIn("DIFF same", p.stdout)
            self.assertIn("cases 2 differing 1", p.stdout)
            self.assertEqual(self.run_tool(["--compare", a, a]).returncode, 0)

    def test_help_prints_usage_and_starts_no_run(self):
        for args, code in ((["--help"], 0), (["-h"], 0), ([], 2)):
            p = self.run_tool(args)
            self.assertEqual(p.returncode, code, p.stdout + p.stderr)
            self.assertIn("usage", p.stdout)
            self.assertNotIn("cases", p.stdout)                # the summary line a run prints
        self.assertFalse(os.path.exists(os.path.join(ROOT, "--help")))

    def test_a_call_that_hashes_nothing_is_an_error(self):
        """A misspelt --paths hashed nothing and exited 0; two such files compared as equal."""
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "out.json")
            for args in ([out, "--paths", "wrld"], [out, "--path_s", "world"], [out, "--seeds", "0"],
                         [out, "--workers", "0"],
                         [out, "--compare", out, out], ["--compare", out], ["--compare", out, out]):
                p = self.run_tool(args)
                self.assertEqual((p.returncode, p.stdout), (2, ""), args)
                self.assertNotIn("Traceback", p.stderr, args)
                self.assertFalse(os.path.exists(out))
            for cases, code in (({}, 2), ([1], 2), ({"a": {"error": "no such spec"}}, 1), ({"a": {"h": 1}}, 0)):
                with open(out, "w", encoding="utf-8") as f:
                    json.dump(cases, f)
                self.assertEqual(self.run_tool(["--compare", out, out]).returncode, code, cases)

    def world_case(self, seed, hash_seed="0"):
        p = self.run_tool(["--one", "world", seed, "1"], hash_seed)
        lines = [x for x in p.stdout.splitlines() if x.startswith("@@")]
        self.assertTrue(lines, p.stderr[-800:])
        return json.loads(lines[-1][2:])

    def test_a_world_case_hashes_the_same_in_two_processes(self):
        self.assertEqual(self.world_case("0", "0"), self.world_case("0", "1"))

    def test_a_world_case_hashes_what_the_robot_sees(self):
        # a look's message is the same in every house: only its observation can tell seed 0 from seed 1
        self.assertNotEqual(self.world_case("0")["looks"], self.world_case("1")["looks"])

    def harness_case(self, mode):
        env = child_env(self.home, PYTHONHASHSEED="0", HOUSE_SIM_RUN_CACHE="0", HOUSE_SIM_HOUSE_CACHE="off")
        p = subprocess.run([sys.executable, "-c", HARNESS_CASE, mode, "T-6907cdd35852b0-01", "0"], cwd=ROOT, env=env,
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        lines = [x for x in p.stdout.splitlines() if x.startswith("@@")]
        self.assertTrue(lines, p.stderr[-800:])
        return json.loads(lines[-1][2:])

    def test_a_harness_case_hashes_only_the_agents_house(self):
        plain, decoy = self.harness_case("plain"), self.harness_case("decoy")
        self.assertEqual(plain["hashes"], decoy["hashes"])
        nothing = hashlib.sha256().hexdigest()          # a tool that hashed no step would pass the line above
        self.assertNotIn(nothing, (plain["hashes"]["results"], plain["hashes"]["states"]))
        self.assertTrue(plain["restored"] and decoy["restored"])


if __name__ == "__main__":
    unittest.main()
