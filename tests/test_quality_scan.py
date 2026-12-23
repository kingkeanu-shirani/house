"""tools/quality_scan.py: the tree has no findings, and the scan still sees each pattern."""
import importlib.util
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("quality_scan", ROOT / "tools" / "quality_scan.py")
quality_scan = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(quality_scan)

BAD = '''import json
import os


class Case:
    def test_a(self):
        return 1

    def test_a(self):
        return 2

    async def test_b(self):
        return 1

    async def test_b(self):
        return 2

    def _pick(self):
        return getattr(self, "_do_" + os.sep)

    def _do_wipe(self):
        return self._pick()


def in_a_child():
    return ["-c", "from bad import in_a_child; in_a_child()"]


def orphan(x):
    def inner():
        return 1

    def inner():
        return 2
    if x:
        return {"a": 1, "a": 2}
    elif x:
        return 3
    return inner() or x and x
    print(x)


async def stray():
    """stray"""


VALUE = 1.0 if os.sep else 1.0
'''


class QualityScanTests(unittest.TestCase):
    def test_the_tree_has_no_findings(self):
        findings, _ = quality_scan.scan(ROOT)
        self.assertEqual(findings, [])

    def test_each_pattern_is_found_and_names_in_strings_count_as_uses(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "bad.py").write_text(BAD, encoding="utf-8")
            subprocess.run(["git", "init", "-q"], cwd=folder, check=True)
            subprocess.run(["git", "add", "bad.py"], cwd=folder, check=True)
            findings, _ = quality_scan.scan(root)
        text = "\n".join(findings)
        for message in ("unused import: json", "redefined: test_a", "redefined: test_b", "redefined: inner",
                        "dead function: orphan", "dead function: stray", "repeated dict key 'a'",
                        "repeated condition", "the same operand twice", "unreachable code", "same branches"):
            self.assertIn(message, text)
        self.assertNotIn("_do_wipe", text)
        self.assertNotIn("in_a_child", text)
        self.assertEqual(len(findings), 11)


if __name__ == "__main__":
    unittest.main()
