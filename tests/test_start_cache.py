"""What an episode's start costs, kept on disk (generator/disk_cache.py for houses, eval/run._kept for the rest): the next
process gets the same answer without the work, nothing of a hidden seed is written, and a result with an error in it or
one that JSON changes is not kept. And the work nobody reads: a realistic step works out no verdict."""
import gc
import json
import os
import shutil
import tempfile
import unittest
import weakref
from pathlib import Path
from unittest import mock

from house_sim import generator
from house_sim.compiler import load_authored
from house_sim.eval import run, splits
from house_sim.generator import disk_cache
from house_sim.kernel.engine import HouseEnv
from house_sim.kernel.plugins import load_domains
from house_sim.kernel.predicates import digest
from house_sim.tasks import verify
from house_sim.tasks.runner import Runner, build, make_env

LEGACY, HARD = "T-ce25a2474ffb3d-01", "T-457afb032d7be7-01"       # HARD: a schema-4 spec whose answer is a branch
HIDDEN = splits.PRIVATE_BASE + 5


class CacheCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        load_domains()
        cls.specs = load_authored()[0]

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="start_cache_"))
        self.addCleanup(shutil.rmtree, str(self.tmp), True)
        env = mock.patch.dict(os.environ, {"HOUSE_SIM_RUN_CACHE": "1", "HOUSE_SIM_RUN_CACHE_DIR": str(self.tmp / "runs"),
                                           "HOUSE_SIM_HOUSE_CACHE": str(self.tmp / "houses")})
        env.start()
        self.addCleanup(env.stop)
        self.new_process()
        self.addCleanup(self.new_process)

    def new_process(self):
        for memo in (generator._CACHE, run._VACUOUS, run._HARDENING, run._BRANCH_TRACES, run._COVERAGE):
            memo.clear()
        disk_cache._VERIFIED.clear()

    def files(self):
        return [p for p in self.tmp.rglob("*") if p.is_file()]


class HouseTests(CacheCase):
    def test_a_task_build_reads_the_house_the_last_process_built(self):
        first = build(self.specs[LEGACY], 3)
        self.assertEqual(len(self.files()), 1)
        self.new_process()
        disk_cache._VERIFIED.add(str(self.files()[0].parent))       # (its first hit is compared with a fresh build)
        with mock.patch.object(generator, "_generate", side_effect=AssertionError("built again")):
            second = build(self.specs[LEGACY], 3)
        self.assertEqual(digest(second[0]), digest(first[0]))
        self.assertEqual(second[1:], first[1:])

    def test_the_first_house_read_is_compared_with_a_fresh_build(self):
        build(self.specs[LEGACY], 3)
        self.new_process()
        with mock.patch.object(disk_cache, "_generate", side_effect=lambda seed, kwargs: {"rooms": {}}):
            with self.assertRaises(disk_cache.CacheError):
                build(self.specs[LEGACY], 3)

    def test_generate_house_itself_never_reads_the_disk(self):
        """The generator's own tests and tools see what the code builds now."""
        generator.generate_house(3)
        self.assertEqual(self.files(), [])

    def test_a_new_fingerprint_clears_old_houses_away(self):
        for name in ("a", "b", "c"):
            (self.tmp / "houses" / name).mkdir(parents=True)
            (self.tmp / "houses" / name / "1_x.json.gz").write_bytes(b"old")
        build(self.specs[LEGACY], 3)
        self.assertEqual(len(list((self.tmp / "houses").iterdir())), 2)     # this code's and the last one's


class HiddenSeedTests(CacheCase):
    def test_nothing_of_a_hidden_seed_is_written(self):
        self.assertEqual(disk_cache.PRIVATE_BASE, splits.PRIVATE_BASE)
        spec = self.specs[LEGACY]
        config, task, _ = build(spec, HIDDEN)
        run.episode_vacuous(spec, config, task, HIDDEN, "realistic", "room")        # (private= not given: the seed says it)
        self.assertEqual(self.files(), [])
        for seed in (splits.PRIVATE_BASE, HIDDEN, splits.PRIVATE_END + 1):
            with mock.patch.object(disk_cache, "_generate", return_value={"rooms": {}}):
                disk_cache.house(seed, {"gen": 2})
            self.assertEqual(self.files(), [], seed)
        # a branch spec's reference on the hidden seed: its public seeds' traces are kept, its own is not
        kept = []
        real = run._kept
        with mock.patch.object(run, "_kept", lambda *a, **k: kept.append(k["public"]) or real(*a, **k)), \
                mock.patch.object(verify, "reference_run", lambda *a, **k: (None, None, mock.Mock(trace=[]))):
            task = build(self.specs[HARD], 0, hardening={})[1]
            run.branch_diff_for(self.specs[HARD], task, HIDDEN, "geometric")
        self.assertEqual(kept.count(False), 1)
        self.assertGreater(kept.count(True), 0)
        self.assertEqual([p for p in self.files() if str(HIDDEN) in p.name or str(HIDDEN) in p.read_text("latin-1")], [])


class KeptTests(CacheCase):
    def kept(self, value, **kw):
        made = []
        got = [run._kept({}, "test", "key", lambda: made.append(1) or value, **dict({"public": True}, **kw)) for _ in range(2)]
        self.assertEqual(got, [value, value])
        return len(made)

    def test_a_result_is_worked_out_once_per_machine(self):
        self.assertEqual(self.kept({"a": [1, 0.1]}), 1)

    def test_false_is_a_result_too(self):
        self.assertEqual(self.kept(False), 1)

    def test_what_must_not_be_kept_is_worked_out_again(self):
        for value, kw in (((1, 2), {}), ({1: 2}, {}), ({"a": 1}, {"public": False}), ({"b": 1}, {"whole": lambda: False})):
            self.assertEqual(self.kept(value, **kw), 2, (value, kw))
        self.assertEqual(self.files(), [])
        with mock.patch.dict(os.environ, {"HOUSE_SIM_RUN_CACHE": "0"}):
            self.assertEqual(self.kept({"c": 1}), 2)

    def test_another_code_or_environment_is_another_result(self):
        self.kept({"a": 1})
        for change in (mock.patch.object(verify, "_fingerprint", lambda: "other code"),
                       mock.patch.dict(os.environ, {"HOUSE_SIM_STRICT": "2"}),
                       mock.patch.object(run, "_ledger_data_digest", lambda: "other data")):
            with change:
                self.assertEqual(self.kept({"a": 2}), 1)

    def test_an_episodes_start_is_the_same_from_the_disk(self):
        """The allowances, the branch diff and the idle verdict of a schema-4 and a legacy spec."""
        def start():
            hard, legacy = self.specs[HARD], self.specs[LEGACY]
            task = run.episode_build(hard, 1, "geometric", "realistic")[1]
            config, old, _ = build(legacy, 0)
            return json.dumps([run.episode_hardening(hard, "realistic"), run.branch_diff_for(hard, task, 1, "geometric"),
                               run.episode_vacuous(legacy, config, old, 0, "realistic", "room")], sort_keys=True)
        first = start()
        self.new_process()
        again = AssertionError("worked out again")
        with mock.patch.object(verify, "reference_run", side_effect=again), \
                mock.patch.object(verify, "idle_meets_goal", side_effect=again):
            self.assertEqual(start(), first)

    def test_allowances_with_a_failed_reference_are_not_kept(self):
        with mock.patch("house_sim.tasks.seeds.coverage", lambda s: {"seeds": [0]}):
            with mock.patch.object(verify, "reference_run", side_effect=OSError("disk full")):
                run.episode_hardening(self.specs[HARD], "realistic")
        self.assertFalse((self.tmp / "runs").exists())


class PruneTests(unittest.TestCase):
    def test_two_processes_may_clear_the_same_old_houses(self):
        """A run in four processes after a code change: each clears the old folder, and the slower one met a file already gone."""
        with tempfile.TemporaryDirectory() as tmp:
            for n, name in enumerate(("aaaa", "bbbb", "cccc")):
                (Path(tmp) / name).mkdir()
                for i in range(3):
                    (Path(tmp) / name / "{}_x.json.gz".format(i)).write_bytes(b"old")
                os.utime(str(Path(tmp) / name), (n, n))
            unlink = Path.unlink

            def other_first(path, *args, **kwargs):
                unlink(path)
                return unlink(path, *args, **kwargs)
            with mock.patch.object(Path, "unlink", other_first):
                self.assertEqual(sorted(disk_cache.prune(keep=2, root=tmp)), ["aaaa", "bbbb"])
            self.assertEqual([p.name for p in Path(tmp).iterdir()], ["cccc"])


class NoVerdictTests(unittest.TestCase):
    def test_a_realistic_step_works_out_no_verdict_and_ends_the_same(self):
        load_domains()
        config, task, _ = build(load_authored()[0][LEGACY], 0)
        ends = []
        for raw in (False, True):
            env = make_env(config, task, 0, perception="realistic")
            env.raw_results = raw
            real, calls = env.evaluate, []
            with mock.patch.object(HouseEnv, "evaluate", lambda self: calls.append(1) or real()):
                result = env.step("wait", seconds=30)
            self.assertEqual(("evaluation" in result, len(calls)), (raw, int(raw)))
            ends.append(digest(env.finish()))
        self.assertEqual(ends[0], ends[1])

    def test_steps_nobody_judges_change_no_later_reward_snapshot_or_verdict(self):
        """The task runner turns a step's verdict off: 5 to 40 % of a check's time, and nothing there read it."""
        load_domains()
        config, task, _ = build(load_authored()[0][LEGACY], 0)
        seen = []
        for judged in (True, False):
            env = make_env(config, task, 0)
            env.judge_steps = judged
            for command in (("look",), ("wait",), ("nonsense",)):       # a refused step costs score
                result = env.step(*command, **({"seconds": 30} if command == ("wait",) else {}))
                self.assertEqual({"evaluation", "reward", "terminated", "truncated"} <= set(result), judged)
            with tempfile.TemporaryDirectory() as tmp:
                env.save(Path(tmp) / "env.json")
                forked = HouseEnv.load(Path(tmp) / "env.json")
            env.judge_steps = forked.judge_steps = True             # (a fork keeps the switch)
            last = env.step("nonsense")
            self.assertLess(last["reward"], 0)
            seen.append((last["reward"], forked.step("nonsense")["reward"], digest(env.world.s), digest(env.finish())))
        self.assertEqual(seen[0], seen[1])

    def test_the_task_runner_asks_for_no_verdict_and_leaves_the_env_as_it_was(self):
        load_domains()
        config, task, oracle = build(load_authored()[0][LEGACY], 0)
        env = make_env(config, task, 0)
        with mock.patch.object(HouseEnv, "evaluate", side_effect=AssertionError("judged")):
            result = Runner(env, oracle["bindings"]).do("look")
        self.assertTrue(result["ok"])
        self.assertIn("reward", env.step("look"))


class LetGoTests(unittest.TestCase):
    def test_a_finished_episode_is_let_go_of(self):
        """The camera's scene cache held every World for good (its value held its key): 7 MB for each episode played."""
        load_domains()
        config, task, _ = build(load_authored()[0][LEGACY], 0)
        worlds = []
        for _ in range(4):
            env = make_env(config, task, 0, perception="realistic", camera="geometric")
            env.step("look")
            env.step("wait", seconds=60)
            worlds.append(weakref.ref(env.world))
        del env
        gc.collect()
        self.assertLessEqual(sum(1 for w in worlds if w() is not None), 1)      # a one-entry memo may hold the last one


class SuiteTests(unittest.TestCase):
    def test_the_suite_neither_reads_nor_writes_the_shared_caches(self):
        """A test may replace a part of the judge (tests/__init__.py)."""
        import tests
        self.assertIn("HOUSE_SIM_RUN_CACHE", Path(tests.__file__).read_text(encoding="utf-8"))
        self.assertIsNone(disk_cache.cache_root())


if __name__ == "__main__":
    unittest.main()
