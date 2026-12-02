"""tools/determinism_hashes.py: --compare names exactly the differing cases, a world case hashes the same in two
processes with different hash seeds, and its looks hash what the robot sees (two houses give two hashes)."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOL = os.path.join(ROOT, "tools", "determinism_hashes.py")


def run_tool(args, hash_seed="0"):
    env = dict(os.environ, PYTHONHASHSEED=hash_seed, PYTHONIOENCODING="utf-8")
    return subprocess.run([sys.executable, TOOL] + args, cwd=ROOT, env=env, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")


class DeterminismHashToolTests(unittest.TestCase):
    def test_compare_names_only_the_cases_that_differ(self):
        with tempfile.TemporaryDirectory() as d:
            a, b = os.path.join(d, "a.json"), os.path.join(d, "b.json")
            for path, case in ((a, {"h": 1}), (b, {"h": 2})):
                with open(path, "w", encoding="utf-8") as f:
                    json.dump({"same": {"h": 0}, "moved": case}, f)
            p = run_tool(["--compare", a, b])
            self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
            self.assertIn("DIFF moved", p.stdout)
            self.assertNotIn("DIFF same", p.stdout)
            self.assertIn("cases 2 differing 1", p.stdout)
            self.assertEqual(run_tool(["--compare", a, a]).returncode, 0)

    def world_case(self, seed, hash_seed="0"):
        p = run_tool(["--one", "world", seed, "1"], hash_seed)
        lines = [x for x in p.stdout.splitlines() if x.startswith("@@")]
        self.assertTrue(lines, p.stderr[-800:])
        return json.loads(lines[-1][2:])

    def test_a_world_case_hashes_the_same_in_two_processes(self):
        self.assertEqual(self.world_case("0", "0"), self.world_case("0", "1"))

    def test_a_world_case_hashes_what_the_robot_sees(self):
        # a look's message is the same in every house: only its observation can tell seed 0 from seed 1
        self.assertNotEqual(self.world_case("0")["looks"], self.world_case("1")["looks"])


if __name__ == "__main__":
    unittest.main()
