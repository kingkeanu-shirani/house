"""tools/determinism_hashes.py: --compare names exactly the differing cases, and a world case hashes the same in two
processes with different hash seeds."""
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

    def test_a_world_case_hashes_the_same_in_two_processes(self):
        out = []
        for hash_seed in ("0", "1"):
            p = run_tool(["--one", "world", "0", "1"], hash_seed)
            lines = [x for x in p.stdout.splitlines() if x.startswith("@@")]
            self.assertTrue(lines, p.stderr[-800:])
            out.append(json.loads(lines[-1][2:]))
        self.assertEqual(out[0], out[1])


if __name__ == "__main__":
    unittest.main()
