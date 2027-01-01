"""tools/wrong_plans.py: one spec's trial, with each wrong plan failing and the labels it leaves unmet."""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

_PATH = Path(__file__).resolve().parents[1] / "tools" / "wrong_plans.py"
_SPEC = importlib.util.spec_from_file_location("wrong_plans_tool", str(_PATH))
wrong_plans = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(wrong_plans)

CAN = "T-902505feb41f4e-01"  # cleaning: a wrong plan meets the goal and still fails on the mess it makes


class WrongPlansToolTests(unittest.TestCase):
    def test_report_shows_a_failing_wrong_plan_and_why(self):
        lines = wrong_plans.report(wrong_plans.find_spec(CAN), 0)
        text = "\n".join(lines)
        self.assertIn("reference plan:           goal met = True", text)
        self.assertIn("wrong plan 'dumps it from height over the open can (dust cloud)':", text)
        self.assertIn("goal_fraction=1.0  failure reasons=['new_mess', 'soiled']", text)
        self.assertTrue(lines[-1].endswith(": True"), lines[-1])

    def test_file_option_and_unknown_id(self):
        path = Path(__file__).resolve().parents[1] / "tasks" / "authored" / "cleaning__examples.json"
        self.assertEqual(wrong_plans.find_spec(CAN, str(path))["catalog_id"], CAN)
        with self.assertRaises(SystemExit):
            wrong_plans.find_spec("T-0000000000000-01")

    def test_a_spec_that_does_not_build_shows_the_trials_error(self):
        """A KeyError on a field of the finished trial hid the reason."""
        spec = dict(wrong_plans.find_spec(CAN), setup=[{"op": "nonsense"}])
        with self.assertRaises(SystemExit) as stop:
            wrong_plans.report(spec, 0)
        self.assertIn("nonsense", str(stop.exception))

    def test_a_list_file_and_a_spec_without_a_title_are_shown_as_check_takes_them(self):
        spec = {k: v for k, v in wrong_plans.find_spec(CAN).items() if k != "title"}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "list.json"
            path.write_text(json.dumps([spec]), encoding="utf-8")
            lines = wrong_plans.report(wrong_plans.find_spec(CAN, str(path)), 0)
        self.assertTrue(lines[-1].endswith(": True"), lines[-1])


if __name__ == "__main__":
    unittest.main()
