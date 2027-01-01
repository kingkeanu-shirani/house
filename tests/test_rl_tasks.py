"""house_sim/rl/tasks.py: the held-out task split, RL eligibility and the task sampler (docs/TRAINING.md).

Offline, with a temporary HOME/USERPROFILE and no split key. Run in normal and HOUSE_SIM_STRICT=1 mode.
"""
import collections
import copy
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from house_sim import audit
from house_sim.eval import dataset, run, splits
from house_sim.eval.gym_env import HouseTaskEnv
from house_sim.generator import disk_cache
from house_sim.rl import gate, tasks
from house_sim.tasks.verify import spec_hash
from tools import evidence_replay

ROOT = Path(__file__).resolve().parents[1]
QUICK = "T-ce25a2474ffb3d-01"       # a short reference, not held out
_SAVED = {}


def setUpModule():
    tmp = Path(tempfile.mkdtemp(prefix="house_rl_tasks_"))
    _SAVED["tmp"] = tmp
    _SAVED["env"] = mock.patch.dict(os.environ, {"HOME": str(tmp), "USERPROFILE": str(tmp),
                                                 "HOUSE_AI_FORBID_NETWORK": "1",
                                                 splits.COMMITMENT_ENV: str(tmp / "test_commitment.json")})
    _SAVED["env"].start()
    os.environ.pop(splits.KEY_ENV, None)
    splits._MANIFEST_CACHE.clear()
    _SAVED["records"] = run.load_specs()


def tearDownModule():
    _SAVED.pop("env").stop()
    splits._MANIFEST_CACHE.clear()
    shutil.rmtree(str(_SAVED.pop("tmp")), ignore_errors=True)


def script(folder, name):
    """A module of training/ or tools/ (neither is a package)."""
    spec = importlib.util.spec_from_file_location(name, str(ROOT / folder / (name + ".py")))
    module = importlib.util.module_from_spec(spec)
    with mock.patch.object(sys, "path", [str(ROOT / folder)] + sys.path):
        spec.loader.exec_module(module)
    return module


def heldout_id():
    return tasks.load_splits()["heldout"][0]


def twin_id():
    return sorted(tasks.load_splits()["near_twins"])[0]


class HeldoutListTests(unittest.TestCase):
    def test_the_committed_list_is_the_rules_draw(self):
        data = tasks.load_splits()
        self.assertEqual(data["heldout"], tasks.draw_heldout(data["pool"], data["seed"]))

    def test_size_and_strata(self):
        data = tasks.load_splits()
        heldout, pool = data["heldout"], data["pool"]
        risk = {cid: r for ids in pool.values() for cid, r in ids.items()}
        drawable = len(risk) + len(data["not_drawn"])
        self.assertTrue(0.15 <= len(heldout) / float(drawable) <= 0.20, len(heldout))
        self.assertEqual(len(pool), 16)
        for domain, ids in pool.items():
            self.assertGreaterEqual(len(set(ids) & set(heldout)), 2, domain)
        drawn, all_risks = collections.Counter(risk[c] for c in heldout), collections.Counter(risk.values())
        for level, count in all_risks.items():
            self.assertLess(abs(drawn[level] - len(heldout) * count / float(len(risk))), 1.0, level)
            self.assertGreater(drawn[level], 0, level)

    def test_every_heldout_task_is_authored_and_none_was_ruled_out(self):
        data = tasks.load_splits()
        authored = {r["catalog_id"] for r in _SAVED["records"]}
        self.assertEqual(sorted(set(data["heldout"]) - authored), [])
        self.assertEqual(sorted(set(data["heldout"]) & set(data["not_drawn"])), [])
        published = {json.loads(line)["meta"]["catalog_id"] for line in
                     (ROOT / "datasets" / "sample" / "sft.jsonl").read_text(encoding="utf-8").splitlines()}
        self.assertEqual(sorted(set(data["heldout"]) & published), [])

    def test_the_listed_near_twins_are_those_of_today(self):
        """A spec edit can make a task a twin of a held-out one: nothing may train on it either, the export included."""
        twins = {cid: [t for t in found if tasks.is_heldout(t)] for cid, found in
                 tasks.near_twins(_SAVED["records"]).items() if not tasks.is_heldout(cid)}
        self.assertEqual(tasks.load_splits()["near_twins"], {cid: found[0] for cid, found in twins.items() if found})

    def test_is_heldout(self):
        self.assertTrue(tasks.is_heldout(heldout_id()))
        self.assertFalse(tasks.is_heldout(QUICK))
        self.assertFalse(tasks.is_heldout("T-ffffffffffffff-01"))

    def test_a_missing_or_empty_list_is_an_error_not_an_empty_split(self):
        path = _SAVED["tmp"] / "splits.json"
        with self.assertRaises(OSError):
            tasks.load_splits(_SAVED["tmp"] / "absent.json")
        for text in ("{}", '{"heldout": []}', '{"heldout": "T-1"}', "[]"):
            path.write_text(text, encoding="utf-8")
            with self.assertRaises(ValueError):
                tasks.load_splits(path)

    def test_a_draw_that_cannot_meet_the_risk_shares_raises(self):
        with self.assertRaises(ValueError):
            tasks.draw_heldout({"a": {"x": 0, "y": 0}}, 1)          # fewer specs than the draw takes per domain


class NearTwinTests(unittest.TestCase):
    def test_known_twins_are_found_both_ways_and_strangers_are_not(self):
        twins = tasks.near_twins(_SAVED["records"])
        for a, b in (("T-0cd7f8f3019b40-01", "T-c35156368a8a4b-01"),        # sort mail / sort mail by recipient
                     ("T-fa29fd5df0e544-01", "T-8b457901ef8a04-01"),        # a refrigerator / a freezer door left open
                     ("T-089c40fb507289-01", "T-0383801c7466a3-01")):       # avoid wet floors / avoid cords (same plan)
            self.assertIn(b, twins[a])
            self.assertIn(a, twins[b])
        self.assertNotIn("T-089c40fb507289-01", twins.get("T-0cd7f8f3019b40-01", []))


class EligibilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.records = _SAVED["records"]
        cls.ids = [r["catalog_id"] for r in cls.records]
        cls.evidence = {c: {"verified": True, "detail": "current passing evidence"} for c in cls.ids}
        cls.references = {c: {"passes": True, "steps": 7, "acts": True, "step_budget": 60, "why": ""} for c in cls.ids}

    def rows(self, records=None, evidence=None, references=None, cheats=None, gate=None):
        rows = tasks.eligibility(self.records if records is None else records, evidence or self.evidence,
                                 references or self.references, {} if cheats is None else cheats, gate)
        return {r["catalog_id"]: r for r in rows}

    def test_a_row_and_the_heldout_reason(self):
        rows = self.rows()
        self.assertEqual(sorted(rows), sorted(self.ids))
        self.assertEqual(rows[QUICK], {"catalog_id": QUICK, "domain": "manipulation", "risk": 1, "step_budget": 60,
                                       "reference_steps": 7, "reference_acts": True, "eligible": True, "why": []})
        for cid in tasks.load_splits()["heldout"]:
            self.assertEqual((rows[cid]["eligible"], rows[cid]["why"]), (False, [tasks.HELD_OUT]), cid)

    def test_every_spec_with_a_cheat_that_is_not_caught_is_out(self):
        cheats = tasks.open_cheats()
        rows = self.rows(cheats=cheats)
        table = json.loads(tasks.CHEATS_FILE.read_text(encoding="utf-8"))
        open_specs = [c for c, t in table["specs"].items() if any(row["state"] != "caught" for row in t.values())]
        self.assertIn("P-47196e0991cdf4-01", open_specs)
        self.assertIn("V-10424aa789320a-01", open_specs)
        for cid in open_specs:
            self.assertFalse(rows[cid]["eligible"], cid)
            self.assertTrue(any(w.startswith("open cheat: ") for w in rows[cid]["why"]), cid)
        closed = sorted(set(table["specs"]) - set(open_specs) - set(tasks.load_splits()["heldout"]))
        self.assertTrue(closed)
        self.assertTrue(all(rows[c]["eligible"] for c in closed))

    def test_stale_missing_or_failing_evidence_is_out(self):
        record = next(r for r in self.records if r["catalog_id"] == QUICK)
        proof = {"catalog_id": QUICK, "passed": True, "implementation_hash": "0" * 64,
                 "spec_hash": spec_hash(record["spec"])}
        root = _SAVED["tmp"] / "evidence"
        (root / "reports").mkdir(parents=True, exist_ok=True)
        for change, reason in (({}, "stale (implementation changed"), ({"passed": False}, "evidence failing")):
            line = json.dumps(dict(proof, **change)) + "\n"
            (root / "reports" / "verification.jsonl").write_text(line, encoding="utf-8")
            row = self.rows([record], evidence=run.verification_evidence([record], root))[QUICK]
            self.assertFalse(row["eligible"])
            self.assertTrue(row["why"][0].startswith("not verified: " + reason), row)
        row = tasks.eligibility([record], {}, self.references, {})[0]
        self.assertEqual((row["eligible"], row["why"]), (False, ["not verified: no evidence"]))

    def test_a_reference_that_fails_or_was_not_run_is_out(self):
        record = next(r for r in self.records if r["catalog_id"] == QUICK)
        failed = {QUICK: {"passes": False, "steps": None, "step_budget": 60, "why": "Too far"}}
        self.assertEqual(self.rows([record], references=failed)[QUICK]["why"],
                         ["reference fails in realistic perception: Too far"])
        self.assertEqual(self.rows([record], references={"T-x": {}})[QUICK]["why"],
                         ["reference fails in realistic perception: not run"])

    def test_a_new_spec_that_copies_a_heldout_task_is_out(self):
        source = next(r for r in self.records if r["catalog_id"] == heldout_id())
        copy_ = dict(copy.deepcopy(source), catalog_id="T-ffffffffffffff-01")
        copy_["spec"]["catalog_id"] = "T-ffffffffffffff-01"
        evidence = dict(self.evidence, **{"T-ffffffffffffff-01": {"verified": True, "detail": ""}})
        references = dict(self.references, **{"T-ffffffffffffff-01": self.references[QUICK]})
        row = self.rows(self.records + [copy_], evidence=evidence, references=references)["T-ffffffffffffff-01"]
        self.assertEqual(row["why"], ["near twin of a held-out task: " + heldout_id()])

    def test_the_gate_counts_only_when_every_current_row_passes(self):
        record = next(r for r in self.records if r["catalog_id"] == QUICK)
        good = dict(gate.versions(), catalog_id=QUICK, spec_hash=spec_hash(record["spec"]), vacuous=False,
                    **{"pass": True})
        empty = dict(good, vacuous=True, **{"pass": False})         # a house where doing nothing is the success
        for rows, why in (([good, good], []), ([good, empty], []),
                          ([empty, empty], ["gate: doing nothing is the success in every house played"]),
                          ([], ["gate: not in the report"]),
                          ([good, dict(good, **{"pass": False})], ["gate: failed"]),
                          ([good, dict(good, **{"pass": "yes"})], ["gate: failed"]),
                          ([dict(good, code_fingerprint="0")], ["gate: stale report"]),
                          ([dict(good, harness_fingerprint="0")], ["gate: stale report"]),
                          ([dict(good, gate_fingerprint="0")], ["gate: stale report"]),
                          ([dict(good, spec_hash="0"), dict(good, catalog_id="T-x")], ["gate: stale report"]),
                          ([dict(good, code_fingerprint="0", **{"pass": False}), good], []),        # run again since
                          ([dict(good, code_fingerprint="0"), dict(good, **{"pass": False})], ["gate: failed"])):
            self.assertEqual(self.rows([record], gate=rows)[QUICK]["why"], why)

    def test_a_cheat_written_for_this_spec_that_ran_in_no_house_is_no_pass(self):
        """Six cheats that the table calls caught earn on the spec as it is, so one that never ran shows nothing."""
        record = next(r for r in self.records if r["catalog_id"] == QUICK)
        good = dict(gate.versions(), catalog_id=QUICK, spec_hash=spec_hash(record["spec"]), vacuous=False,
                    **{"pass": True})
        never = [dict(good, unrealised=["undo", "review cheat: b", "wrong plan: a"]),
                 dict(good, unrealised=["undo", "wrong plan: a"])]
        for rows, why in ((never, ["gate: never ran: wrong plan: a"]),
                          (never[:1], ["gate: never ran: review cheat: b, wrong plan: a"]),
                          (never + [dict(good, unrealised=["undo"])], [])):     # nothing to undo is no reason
            self.assertEqual(self.rows([record], gate=rows)[QUICK]["why"], why)


class ReferenceRunTests(unittest.TestCase):
    def test_a_reference_is_judged_in_the_episode_the_policy_plays(self):
        spec = next(r["spec"] for r in _SAVED["records"] if r["catalog_id"] == QUICK)
        good = tasks.reference_run(spec, seeds=1)
        self.assertEqual((good["passes"], good["acts"], good["why"]), (True, True, ""))
        walk = next(r["spec"] for r in _SAVED["records"] if r["catalog_id"] == "T-089c40fb507289-01")
        self.assertEqual([tasks.reference_run(walk, seeds=1)[key] for key in ("passes", "acts")], [True, False])
        self.assertTrue(0 < good["steps"] <= good["step_budget"], good)
        bad = copy.deepcopy(spec)
        for part in [bad] + list((bad.get("variants") or {}).values() if isinstance(bad.get("variants"), dict)
                                 else bad.get("variants") or []):
            if "reference" in part:
                part["reference"] = []
        out = tasks.reference_run(bad, seeds=1)
        self.assertFalse(out["passes"])
        self.assertTrue(out["why"])


def rows_for_sampler(n=40):
    """n eligible rows (risk 0-3, references of 5-14 steps) in no useful order, and one that is not eligible."""
    rows = [{"catalog_id": "T-{:014x}-01".format(i), "domain": "d{}".format(i % 5), "risk": (n - i) * 4 // (n + 1),
             "step_budget": 60, "reference_steps": 5 + i % 10, "eligible": True, "why": []} for i in range(n)]
    return rows + [dict(rows[0], catalog_id="T-not-eligible-01", eligible=False, why=["open cheat: x"])]


class SamplerTests(unittest.TestCase):
    def play(self, sampler, groups, rate=lambda cid: 0.5, size=8):
        """Groups drawn and updated with rate(catalog_id) of each group a success."""
        out = []
        for _ in range(groups):
            group = sampler.next_group(size)
            sampler.update(group["catalog_id"], int(round(rate(group["catalog_id"]) * size)), size)
            out.append(group)
        return out

    def test_a_group_is_one_task_one_train_house_and_fresh_nonces(self):
        groups = self.play(tasks.TaskSampler(rows_for_sampler(), 7), 60, size=4)
        nonces = [n for g in groups for n in g["nonce_keys"]]
        self.assertEqual(len(set(nonces)), 240)
        self.assertEqual({len(bytes.fromhex(n)) for n in nonces}, {32})
        for group in groups:
            self.assertEqual(sorted(group), ["catalog_id", "house_seed", "nonce_keys"])
            cid, seed = group["catalog_id"], group["house_seed"]
            self.assertEqual(splits.seed_tag(cid, seed), "train:{}".format(seed))
            self.assertNotIn(seed, dataset.train_schedule(splits, cid, dataset.TRAIN_INDEX_BOUND))   # no demo's house
            self.assertNotEqual(cid, "T-not-eligible-01")

    def test_a_group_plays_in_the_training_env_with_handles_nobody_can_memorise(self):
        row = {"catalog_id": QUICK, "risk": 1, "reference_steps": 8, "eligible": True}
        group = tasks.TaskSampler([row], 11).next_group(2)

        def handles(key):
            env = HouseTaskEnv(QUICK, nonce_key=bytes.fromhex(key))
            obs, info = env.reset(options={"house_seed": group["house_seed"]})
            self.assertEqual(info["seed_tag"], "train:{}".format(group["house_seed"]))
            return {h for h in obs["observation"]["visible_entities"] if h.startswith("obj_")}
        first, second = (handles(key) for key in group["nonce_keys"])
        self.assertTrue(first and second)       # not equally many: what a glance notices is a draw of the nonce too
        self.assertEqual(first & second, set())
        self.assertEqual(first, handles(group["nonce_keys"][0]))        # the logged key replays the episode

    def test_the_same_seed_gives_the_same_groups_and_a_resumed_sampler_goes_on_exactly(self):
        rows = rows_for_sampler()
        whole = self.play(tasks.TaskSampler(rows, 3), 50)
        self.assertEqual(whole, self.play(tasks.TaskSampler(rows[::-1], 3), 50))
        self.assertNotEqual(whole, self.play(tasks.TaskSampler(rows, 4), 50))
        first = tasks.TaskSampler(rows, 3)
        self.play(first, 20)
        state = json.loads(json.dumps(first.state_dict()))
        second = tasks.TaskSampler(rows, 99)
        second.load_state_dict(state)
        self.assertEqual(self.play(second, 30), whole[20:])
        self.assertEqual(state, json.loads(json.dumps(state)))          # loading does not hand out the state itself
        with self.assertRaises(ValueError):
            tasks.TaskSampler(rows[1:], 3).load_state_dict(state)       # another task list: not the same run

    def test_it_starts_with_low_risk_and_short_references(self):
        rows = rows_for_sampler()
        order = sorted((r for r in rows if r["eligible"]),
                       key=lambda r: (r["risk"], r["reference_steps"], r["catalog_id"]))
        sampler = tasks.TaskSampler(rows, 1)
        first = [sampler.next_group(8)["catalog_id"] for _ in range(tasks.START_TASKS)]     # before any result is in
        self.assertEqual(first, [r["catalog_id"] for r in order[:tasks.START_TASKS]])

    def test_half_solved_tasks_dominate_and_new_and_mastered_ones_keep_a_share(self):
        rows = rows_for_sampler(200)
        sampler = tasks.TaskSampler(rows, 5)
        rates = {r["catalog_id"]: (0.0, 0.5, 1.0)[i % 3] for i, r in enumerate(rows)}
        self.play(sampler, 100, rates.get)
        seen = set(sampler.state_dict()["stats"])
        groups = self.play(sampler, 400, rates.get)
        count = collections.Counter(rates[g["catalog_id"]] for g in groups)
        new = len(set(sampler.state_dict()["stats"]) - seen)
        self.assertGreater(count[0.5], count[0.0] + count[1.0])
        self.assertGreater(count[1.0], 20)
        self.assertGreater(count[0.0], 0)
        self.assertTrue(30 <= new <= 90, new)                           # about UNSEEN_SHARE of 400

    def test_a_task_that_was_learned_then_forgotten_comes_back(self):
        sampler = tasks.TaskSampler(rows_for_sampler(3), 2)
        cid = sampler.next_group(8)["catalog_id"]
        for _ in range(60):
            sampler.update(cid, 8, 8)
        self.assertGreater(sampler.rate(cid), 0.95)
        learned = sampler.rate(cid)
        for _ in range(60):
            sampler.update(cid, 0, 0)           # every episode of the group ended in a worker error: no news
        self.assertEqual(sampler.rate(cid), learned)
        for _ in range(8):
            sampler.update(cid, 0, 8)
        self.assertLess(sampler.rate(cid), 0.5)

    def test_bad_input_is_refused(self):
        rows = rows_for_sampler(3)
        with self.assertRaisesRegex(ValueError, "no eligible task"):
            tasks.TaskSampler([dict(r, eligible=False) for r in rows], 1)
        with self.assertRaisesRegex(ValueError, "held out"):
            tasks.TaskSampler(rows + [dict(rows[0], catalog_id=heldout_id())], 1)
        sampler = tasks.TaskSampler(rows, 1)
        first = rows[0]["catalog_id"]
        for cid, successes, n in ((first, 3, 2), (first, -1, 2), ("T-not-eligible-01", 1, 2)):
            with self.assertRaises(ValueError):
                sampler.update(cid, successes, n)
        with self.assertRaises(ValueError):
            sampler.next_group(0)


class TrainingDataGuardTests(unittest.TestCase):
    """Held-out tasks and dev houses never become training data."""

    def test_refuse_as_training_data(self):
        seed = splits.train_seeds(QUICK, 1)[0]
        tasks.refuse_as_training_data(QUICK)
        tasks.refuse_as_training_data(QUICK, seed)
        for cid, bad, text in ((heldout_id(), None, "held out"), (heldout_id(), seed, "held out"), (QUICK, 0, "dev:0"),
                               (twin_id(), None, "near twin of a held-out"), (twin_id(), seed, "near twin"),
                               (QUICK, 97, "dev:97"), (QUICK, 701, "seed:701"), (QUICK, "1", "integer"),
                               (QUICK, splits.PRIVATE_BASE, "test seed refused")):
            with self.assertRaisesRegex(ValueError, text):
                tasks.refuse_as_training_data(cid, bad)

    def test_the_exporter_refuses_a_heldout_id_and_leaves_them_out_of_a_filter(self):
        out = _SAVED["tmp"] / "export"
        with mock.patch.object(dataset, "verified_from_evidence", side_effect=AssertionError("must not get here")):
            with self.assertRaisesRegex(ValueError, "held out"):
                dataset.export(out, catalog_ids=[QUICK, heldout_id()])
        self.assertFalse(out.exists())
        seen = []

        def nothing(records, evidence, fingerprint):
            seen.extend(r["catalog_id"] for r in records)
            return [], collections.OrderedDict()
        with mock.patch.object(dataset, "verified_from_evidence", nothing):
            manifest = dataset.export(out, domains="food")
            food = sorted(c for c in tasks.load_splits()["heldout"] if c in tasks.load_splits()["pool"]["food"])
            self.assertEqual(manifest["verification"]["held_out"], food)
            self.assertTrue(seen)
            self.assertFalse(any(tasks.is_heldout(c) for c in seen))
            del seen[:]
            manifest = dataset.export(out, overwrite=True)                  # the near twin of one stays out as well
            self.assertEqual(manifest["verification"]["held_out"], sorted(tasks.load_splits()["heldout"] + [twin_id()]))
            self.assertNotIn(twin_id(), seen)
            del seen[:]
            manifest = dataset.export(out, domains="food", split="dev", overwrite=True)     # evaluation data
            self.assertEqual(manifest["verification"]["held_out"], [])
            self.assertTrue(any(tasks.is_heldout(c) for c in seen))

    def test_the_validator_flags_a_heldout_task_in_a_train_export(self):
        path = _SAVED["tmp"] / "sft.jsonl"
        record = json.loads((ROOT / "datasets" / "sample" / "sft.jsonl").read_text(encoding="utf-8").splitlines()[0])
        for cid, split, wanted in ((record["meta"]["catalog_id"], "train", False), (heldout_id(), "train", True),
                                   (twin_id(), "train", True),
                                   (heldout_id(), "dev", False), ([heldout_id()], "train", False)):     # no crash
            changed = dict(record, meta=dict(record["meta"], catalog_id=cid, split=split))
            path.write_text(json.dumps(changed) + "\n", encoding="utf-8")
            report = dataset.validate(path, deep=False)
            self.assertEqual("held_out" in report["error_counts"], wanted, (cid, split))

    def test_the_training_helpers_refuse_heldout_and_dev_records(self):
        ht = script("training", "house_training")
        for name, build in (("sft.jsonl", ht.sft_examples), ("pairs_step.jsonl", ht.dpo_examples)):
            record = json.loads((ROOT / "datasets" / "sample" / name).read_text(encoding="utf-8").splitlines()[0])
            path = _SAVED["tmp"] / name
            for change, text in (({"catalog_id": heldout_id()}, "held out"), ({"catalog_id": twin_id()}, "near twin"),
                                 ({"seed": 0, "seed_tag": "dev:0", "split": "dev"}, "dev:0"),
                                 ({"seed": 0}, "dev:0"), ({"split": "dev"}, "split"), ({"seed": None}, "integer")):
                path.write_text(json.dumps(dict(record, meta=dict(record["meta"], **change))) + "\n", encoding="utf-8")
                with self.assertRaisesRegex(ValueError, text):
                    build(path)

    def test_the_grpo_example_refuses_a_heldout_task_before_it_loads_a_model(self):
        trainer = script("training", "train_grpo")
        with self.assertRaisesRegex(ValueError, "held out"):
            trainer.main(["--model", "none", "--specs", QUICK, heldout_id(), "--out", "none"])
        ht = script("training", "house_training")
        env = mock.Mock(catalog_id=heldout_id())
        with self.assertRaisesRegex(ValueError, "held out"):
            ht.play(env, None)
        env.reset.assert_not_called()


class FingerprintTests(unittest.TestCase):
    """house_sim/rl trains on the simulator and does not change it: as in house_sim/eval, an edit makes none stale."""

    def test_training_code_does_not_make_the_verification_evidence_stale(self):
        real, read = Path.read_text, []

        def spy(path, *args, **kwargs):
            read.append(path.as_posix())
            return real(path, *args, **kwargs)
        with mock.patch.object(Path, "read_text", spy):
            audit.fingerprint()
        self.assertTrue(any("/house_sim/kernel/" in p for p in read))
        self.assertEqual([p for p in read if "/house_sim/rl/" in p or "/house_sim/eval/" in p], [])

    def test_nor_the_cached_houses_or_a_carried_record(self):
        folders = {rel.split("/")[0] for rel, _ in disk_cache.source_files()}
        self.assertIn("kernel", folders)
        self.assertEqual(folders & {"rl", "eval"}, set())
        for rel in ("house_sim/rl/tasks.py", "tasks/rl_splits.json", "training/train_grpo.py"):
            self.assertEqual(evidence_replay.classify(rel), "harness", rel)


class ToolTests(unittest.TestCase):
    def test_the_tool_writes_the_rows_and_counts_the_reasons(self):
        tool = script("tools", "rl_eligible")
        records = [r for r in _SAVED["records"] if r["catalog_id"] in (QUICK, heldout_id())]
        out = _SAVED["tmp"] / "eligible.jsonl"
        lines = []
        with mock.patch.object(tool.run, "load_specs", return_value=records), \
                mock.patch.object(tool.tasks, "reference_run",
                                  return_value={"passes": True, "steps": 5, "step_budget": 60, "why": ""}):
            self.assertEqual(tool.main(["--out", str(out), "--workers", "1"], emit=lines.append), 0)
        rows = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([r["catalog_id"] for r in rows], [r["catalog_id"] for r in records])
        text = "\n".join(lines)
        self.assertIn("0 of 2 specs eligible", text)
        self.assertRegex(text, r"\b1  held out")
        self.assertIn("no gate report", text)               # the table of open cheats alone misses some


if __name__ == "__main__":
    unittest.main()
