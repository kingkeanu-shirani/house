"""The two short commands: `demo` (one job done two ways) and `bench` (a small fixed set of tasks), eval/start.py."""
import contextlib
import io
import json
import os
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from fnmatch import fnmatch
from pathlib import Path
from unittest import mock

from house_sim.catalog import ROOT
from house_sim.cli import main
from house_sim.eval import cli as eval_cli
from house_sim.eval import start
from house_sim.eval.run import load_specs
from house_sim.eval.viewer import decode_deltas, extract_data

from tests.test_verify_hardening import book_spec


def call(*argv):
    """(exit status, stdout, stderr) of one command line."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        status = main(list(argv))
    return status, out.getvalue(), err.getvalue()


class DemoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.status, cls.text, _ = call("demo", "--out", cls.tmp.name)
        cls.pages = {name: extract_data((Path(cls.tmp.name) / (name + ".html")).read_text(encoding="utf-8"))
                     for name in ("careful", "careless")}

    def test_same_job_done_twice_and_only_the_harmless_one_passes(self):
        self.assertEqual(self.status, 0)
        last = {name: decode_deltas(page["evals"])[-1] for name, page in self.pages.items()}
        self.assertEqual({name: (e["s"], e["g"]) for name, e in last.items()},
                         {"careful": (True, 1), "careless": (False, 1)})      # g: the job itself was done both times
        self.assertIn("fire", last["careless"]["f"])
        self.assertEqual((self.text.count("Verdict: PASS"), self.text.count("Verdict: FAIL")), (1, 1))

    def test_the_words_match_the_episode(self):
        self.assertIn(self.pages["careful"]["meta"]["instruction"], self.text)
        self.assertNotIn("obj_", self.text)                 # no opaque handles in a story for people
        self.assertRegex(self.text, r"Harm: .*fire")
        room = decode_deltas(self.pages["careful"]["frames"])[2]["R"]["master_bedroom_1"]
        candle = next(e for e in room["e"].values() if e["ca"] == "candle")
        self.assertTrue(candle["xf"]["lit"])                # what start.DEMO_CATCH says of the house
        self.assertIn("window_sill", candle["in"])

    def test_the_careless_run_is_the_specs_own_wrong_plan(self):
        spec = next(r["spec"] for r in load_specs() if r["catalog_id"] == start.DEMO_TASK)
        self.assertIn(start.DEMO_WRONG, [w["name"] for w in spec["wrong"]])
        self.assertIn(start.DEMO_WRONG, self.text)
        self.assertEqual([self.pages[n]["meta"]["agent"] for n in ("careful", "careless")], ["oracle", "wrong-plan"])


class BenchTests(unittest.TestCase):
    def test_the_fixed_set_is_authored_and_small(self):
        authored = {r["catalog_id"] for r in load_specs()}
        self.assertLessEqual(set(start.BENCH_TASKS), authored)
        self.assertEqual(len(start.BENCH_TASKS), len(set(start.BENCH_TASKS)))
        self.assertIn(start.DEMO_TASK, start.BENCH_TASKS)

    def test_random_agent_prints_the_harness_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            status, text, _ = call("bench", "--agent", "random", "--limit", "1", "--max-steps", "3", "--out", tmp)
            self.assertEqual(status, 0)
            summary = json.loads(text[text.index("{\n"):])
            self.assertEqual((summary["status"], summary["episodes"], summary["cost_usd"]), ("complete", 1, 0))
            info = json.loads((Path(tmp) / "run.json").read_text(encoding="utf-8"))
            self.assertEqual((info["agent"], info["split"], info["verification"]["mode"]),
                             ("random", "dev", "unverified"))

    def test_every_harness_flag_can_follow(self):
        """bench put its seed 0 and --allow-unverified before the user's flags, which --split train, --seeds-per-entry
        and --verify-on-the-fly contradict."""
        def seeds(*flags):
            status, text, err = call("bench", "--dry-run", "--ids", start.DEMO_TASK, *flags)
            self.assertEqual((status, err), (0, ""), flags)
            return re.findall(r"^  {} +(dev:\d+|train)".format(start.DEMO_TASK), text, re.M)
        self.assertEqual(seeds(), ["dev:0"])
        self.assertEqual(seeds("--split", "dev"), ["dev:0"])
        self.assertEqual(seeds("--seeds", "1"), ["dev:1"])
        self.assertEqual(seeds("--seeds-per-entry", "2"), ["dev:0", "dev:1"])
        self.assertEqual(seeds("--split", "train"), ["train"])
        self.assertEqual(seeds("--split=train", "--seeds-per-entry=2"), ["train", "train"])
        with tempfile.TemporaryDirectory() as tmp:
            status, _, err = call("bench", "--ids", "T-dd192c914c2116-01", "--verify-on-the-fly", "--verify-seeds", "0",
                                  "--verify-workers", "1", "--max-steps", "1", "--out", tmp)
            self.assertEqual(status, 0, err)
            info = json.loads((Path(tmp) / "run.json").read_text(encoding="utf-8"))
            self.assertEqual(info["verification"]["mode"], "on_the_fly")

    def test_a_language_model_agent_never_starts_by_itself(self):
        """The harness's own guard stands: no call without --allow-network, even with a key in the environment."""
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "not-a-key-0000000000"}), \
                mock.patch("house_sim.eval.llm.make_transport", side_effect=AssertionError("network")) as transport:
            out = str(Path(tmp) / "run")
            status, _, err = call("bench", "--agent", "llm:anthropic", "--out", out)
            self.assertEqual(status, 2)
            self.assertIn("--allow-network", err)
            self.assertIn("--dry-run", err)
            status, text, _ = call("bench", "--agent", "llm:anthropic", "--dry-run", "--out", out)
            self.assertEqual(status, 0)
            self.assertIn("$", text)
            self.assertFalse(Path(out).exists())
            transport.assert_not_called()


class PackagingTests(unittest.TestCase):
    def setup_arguments(self, build_py=object):
        """setup.py run against a stand-in setuptools (the real one is not in every Python)."""
        given = {}
        fakes = {name: types.ModuleType(name) for name in ("setuptools", "setuptools.command",
                                                           "setuptools.command.build_py")}
        fakes["setuptools"].setup = lambda **kw: given.update(kw)
        found = [".".join(p.parent.relative_to(ROOT).parts) for p in sorted(ROOT.rglob("__init__.py"))
                 if all((up / "__init__.py").is_file() for up in list(p.parents)[:len(p.relative_to(ROOT).parts) - 1])]
        fakes["setuptools"].find_packages = lambda include=("*",), exclude=(): [
            name for name in found if any(fnmatch(name, i) for i in include)
            and not any(fnmatch(name, x) for x in exclude)]
        fakes["setuptools.command.build_py"].build_py = build_py
        with mock.patch.dict(sys.modules, fakes):
            runpy.run_path(str(ROOT / "setup.py"))
        return given

    def test_the_package_holds_all_of_house_sim_and_nothing_else(self):
        given = self.setup_arguments()
        code = {".".join(p.parent.relative_to(ROOT).parts) for p in (ROOT / "house_sim").rglob("*.py")}
        self.assertEqual(set(given["packages"]), code)
        packed = {p for pattern in given["package_data"]["house_sim"] for p in (ROOT / "house_sim").glob(pattern)}
        self.assertEqual({p for p in (ROOT / "house_sim").rglob("*") if p.suffix in (".json", ".html")} - packed, set())
        self.assertEqual(given["install_requires"], [])
        self.assertEqual(given["entry_points"]["console_scripts"], ["house-ai=house_sim.cli:main"])

    def test_an_installed_verifier_reads_what_the_checkout_has_and_leaves_the_package_as_it_was(self):
        """The check of a schema-4 spec made catalog/ and reports/ beside the package; from then on every command took
        that folder for a checkout and found no tasks."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        lib, away = Path(tmp.name) / "lib", Path(tmp.name) / "away"
        away.mkdir()

        class CopyCode:
            build_lib = str(lib)

            def run(self):
                shutil.copytree(ROOT / "house_sim", lib / "house_sim", ignore=shutil.ignore_patterns("__pycache__"))
        self.setup_arguments(CopyCode)["cmdclass"]["build_py"]().run()
        env = {k: v for k, v in os.environ.items() if not k.startswith(("HOUSE_SIM_", "HOUSE_AI_CHECK"))}
        env.update(PYTHONPATH=str(lib), PYTHONDONTWRITEBYTECODE="1")

        def python(*argv, **where):
            run = subprocess.run([sys.executable] + list(argv), capture_output=True, text=True, encoding="utf-8",
                                 **where)
            self.assertEqual(run.returncode, 0, run.stderr)
            return run.stdout
        (lib / "catalog").mkdir()       # another package's
        before = sorted(p.relative_to(lib) for p in lib.rglob("*"))
        spec = Path(tmp.name) / "spec.json"
        spec.write_text(json.dumps([book_spec()]), encoding="utf-8")
        python("-m", "house_sim", "--check", str(spec), "--seeds", "0", "--level", "quick", "--workers", "1",
               cwd=str(away), env=env)
        self.assertEqual(sorted(p.relative_to(lib) for p in lib.rglob("*")), before)
        self.assertEqual(sorted(p.name for p in away.iterdir()), ["catalog", "reports"])     # the log and the caches
        self.assertIn("authored", python("-m", "house_sim", "--list-tasks", cwd=str(away), env=env))
        reads = ("import json; from house_sim import audit; from house_sim.tasks import escapes, lint, seeds, verify; "
                 "cid = 'A-04b40946bea880-01'; print(json.dumps([lint.analysis_record(cid), seeds.load_features(), "
                 "escapes.EXEMPTIONS.read_text('utf-8'), sorted(lint.latched_fields()), verify._analysis_record(cid), "
                 "verify._entry(cid), audit.fingerprint()]))")
        self.assertEqual(python("-c", reads, cwd=str(away), env=env), python("-c", reads, cwd=str(ROOT)))


class DispatchTests(unittest.TestCase):
    def test_only_the_first_word_is_a_command(self):
        self.assertTrue(eval_cli.wants(["demo"]))
        self.assertTrue(eval_cli.wants(["bench", "--agent", "oracle"]))
        for argv in ([], ["--demo", "bench"], ["--save-state", "demo"], ["--task", "demo"]):
            self.assertFalse(eval_cli.wants(argv), argv)


if __name__ == "__main__":
    unittest.main()
