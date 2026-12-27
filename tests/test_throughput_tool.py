"""tools/throughput.py: its arithmetic, and one tiny real measurement."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import throughput  # noqa: E402


class RowTests(unittest.TestCase):
    def test_rates_cover_the_time_from_the_first_start_to_the_last_end(self):
        played = [{"pid": 1, "start": 100.0, "end": 110.0, "steps": 50, "peak": 300 * 2 ** 20, "end_reason": "done"},
                  {"pid": 2, "start": 101.0, "end": 130.0, "steps": 70, "peak": 400 * 2 ** 20, "end_reason": "done"}]
        self.assertEqual(throughput.row(2, played),
                         {"workers": 2, "processes": 2, "episodes": 2, "wall_s": 30.0, "episodes_per_min": 4.0,
                          "steps_per_s": 4.0, "peak_mib_per_process": 400, "errors": 0})

    def test_the_table_gives_speed_up_against_the_first_row(self):
        rows = [{"workers": n, "episodes_per_min": e, "steps_per_s": 1.0, "peak_mib_per_process": 300}
                for n, e in ((1, 10.0), (4, 30.0))]
        text = throughput.table({"start": {"first_s": 9.0, "again_s": 2.0}, "rows": rows, "label": "busy",
                                 "machine": {"cpu_model": "X"}})
        self.assertIn("| 4 | 30.0 | 3.0x |", text)
        self.assertIn("busy", text)


class TinyRunTests(unittest.TestCase):
    def test_a_tiny_run_plays_new_houses_and_writes_the_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "t.json"
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(throughput.main(["--tiny", "--workers", "1", "--out", str(out)]), 0)
            doc = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual([(r["workers"], r["processes"], r["episodes"], r["errors"]) for r in doc["rows"]],
                         [(1, 1, 1, 0)])
        self.assertGreater(doc["start"]["first_s"], 0)
        self.assertGreater(doc["start"]["again_s"], 0)
        self.assertNotIn(str(Path.home()), json.dumps(doc))
        seeds = [e["seed"] for e in throughput.episodes(2, tiny=False)]
        self.assertEqual((len(seeds), min(seeds) >= 1000000), (16, True))      # train seeds: houses no one has cached


if __name__ == "__main__":
    unittest.main()
