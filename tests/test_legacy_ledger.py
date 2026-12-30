"""The house ledger on schema 2 / 3 specs (tasks/legacy_ledger.py): a run that meets the goal and leaves the house worse
somewhere the spec does not look fails; a fair way to do the job that the spec's author did not write passes; and the
committed allowances match the authored specs. The runs are in tests/data/collateral_harm.json."""
import copy
import json
import unittest
from pathlib import Path
from unittest import mock

from house_sim.compiler import load_authored
from house_sim.kernel import ledger
from house_sim.kernel.errors import SpecError
from house_sim.kernel.plugins import load_domains
from house_sim.tasks import legacy_ledger, runner, seeds, verify
from house_sim.tasks.runner import build, hardened_schema, make_env
from house_sim.tasks.spec import expand, select_variant
from tests.test_verify_hardening import legacy_spec

ROOT = Path(__file__).resolve().parent.parent
RUNS = json.loads((ROOT / "tests" / "data" / "collateral_harm.json").read_text(encoding="utf-8"))["runs"]


def first_of(state, kind, taken):
    """The first entity of a type, or room of "room:<type>", that the spec has not bound itself."""
    table = state["rooms"] if kind.startswith("room:") else state["entities"]
    return next(e for e in sorted(table) if table[e]["type"] == kind.split(":")[-1] and e not in taken)


def plan_of(run, spec, variant):
    if "plan" in run:
        return run["plan"]
    full = expand(spec)
    if "branch" in run:
        return select_variant(full, run["branch"])[0]["reference"]
    chosen = full if variant is None else select_variant(full, variant)[0]
    return run.get("before_reference", []) + chosen["reference"] + run.get("after_reference", [])


def play(run, spec, seed):
    """(run, evaluation, refused steps) of one listed run, judged as --check judges a wrong plan."""
    config, task, oracle = build(spec, seed)
    env = make_env(config, task, seed)
    names = dict(oracle["bindings"])
    taken = {e for v in names.values() for e in ledger.ids_of(v)}
    names.update({name: first_of(env.world.s, kind, taken) for name, kind in run.get("things", {}).items()})
    runner, _, raised = verify.run_wrong_plan(env, copy.deepcopy(plan_of(run, spec, oracle["variant"])), names)
    if raised is not None:
        raise raised
    return run, env.finish(), runner.failures


class CompiledTests(unittest.TestCase):
    def test_every_legacy_spec_has_an_up_to_date_row(self):
        specs = {c: s for c, s in load_authored()[0].items() if not hardened_schema(s)}
        self.assertEqual(legacy_ledger.stale(specs), [], "run `python -m house_sim --compile-envelopes` and commit "
                                                         "house_sim/data/verify/legacy_envelopes.json")
        for cid, row in ledger.data(legacy_ledger.NAME)["specs"].items():
            self.assertEqual(len(row["branches"]), len(expand(specs[cid]).get("variants") or (None,)), cid)

    def test_a_spec_that_gained_a_branch_still_builds_so_that_it_can_be_recompiled(self):
        cid, row = sorted(ledger.data(legacy_ledger.NAME)["specs"].items())[0]
        self.assertIsNotNone(legacy_ledger.block(cid, 0, {}))
        self.assertIsNone(legacy_ledger.block(cid, len(row["branches"]), {}))

    def test_what_only_judges_a_run_does_not_outdate_its_row(self):
        spec = {"catalog_id": "x", "setup": [], "reference": [{"do": "wait", "seconds": 1}], "success": []}
        same = dict(spec, notes="reworded", success=[{"path": "time_s", "op": "gt", "value": 0}])
        self.assertEqual(legacy_ledger.reference_hash(spec), legacy_ledger.reference_hash(same))

    def test_a_reference_that_passes_on_no_coverage_seed_has_no_row(self):
        spec, real = legacy_spec(), runner.run_plan
        self.assertNotIn(5, seeds.verification_seeds(spec))

        def only_on_five(env, *args, **kwargs):
            if env.seed != 5:
                raise runner.PlanError("no way through")
            return real(env, *args, **kwargs)
        with mock.patch.object(runner, "run_plan", only_on_five), self.assertRaisesRegex(SpecError, "no coverage seed"):
            legacy_ledger.compile_spec(spec)
        self.assertNotEqual(legacy_ledger.reference_hash(spec),
                            legacy_ledger.reference_hash(dict(spec, reference=[{"do": "wait", "seconds": 2}])))


class RunTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        load_domains()
        cls.specs = load_authored()[0]

    def each(self, kind, judge):
        for run in RUNS:
            for seed in run["seeds"] if run["kind"] == kind else ():
                with self.subTest(spec=run["spec"], seed=seed, run=run["name"]):
                    judge(*play(run, self.specs[run["spec"]], seed))

    def test_a_goal_met_at_the_houses_cost_fails_for_the_harm(self):
        def judge(run, result, refused):
            self.assertEqual(bool(refused), run.get("partly_refused", False), refused)
            self.assertEqual(result["goal_fraction"], 1.0)      # nothing but the harm stops it
            self.assertFalse(result["success"])
            self.assertTrue(all(f.startswith("house.") or f in run.get("sets_off", ()) for f in result["failures"]),
                            result["failures"])
        self.each("cheat", judge)

    def test_a_fair_way_its_author_did_not_write_still_passes(self):
        self.each("honest", lambda _run, result, _: self.assertTrue(result["success"], result["failures"]))


if __name__ == "__main__":
    unittest.main()
