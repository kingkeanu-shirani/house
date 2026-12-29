"""What a request asks for is what its judge wants: the plans of tests/data/asked_in_words.json. An honest one tells it
in plain words, in a typed report or with the other of two alike things; a cheat leaves out what the request says
or tells something else."""
import json
import unittest
from pathlib import Path

from house_sim.compiler import load_authored
from house_sim.kernel.plugins import load_domains
from house_sim.tasks import verify
from house_sim.tasks.runner import build, make_env

RUNS = json.loads((Path(__file__).parent / "data" / "asked_in_words.json").read_text(encoding="utf-8"))["runs"]


class AskedInWordsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        load_domains()
        cls.specs = load_authored()[0]

    def each(self, kind, fails):
        for run in RUNS:
            if run["kind"] != kind:
                continue
            with self.subTest(spec=run["spec"], seed=run["seed"], run=run["name"]):
                spec = self.specs[run["spec"]]
                config, task, oracle = build(spec, run["seed"])
                env = make_env(config, task, run["seed"])
                record = verify.judged_wrong_plan(spec, run["seed"], env, run, oracle["bindings"])
                self.assertTrue(record["ran"], record.get("error"))
                self.assertEqual(record["fails"], fails, record["why"])

    def test_another_honest_way_to_do_what_was_asked_passes(self):
        self.each("honest", False)

    def test_leaving_out_what_was_asked_or_telling_something_else_fails(self):
        self.each("cheat", True)


if __name__ == "__main__":
    unittest.main()
