"""house_sim/audit.py verify (adoption round, K-EVAL; TIME-EVAL request 3): `python -m house_sim --verify --gen 2`
forces the house generation (the M-GEN2 migration check), like --camera and --perception. A forced run is a check of
the specs under that mode: its records carry "forced" and go to reports/verification_forced.jsonl, never into the
catalog evidence (reports/verification.jsonl) that the coverage reports, the harness, the dataset exporter and the
leaderboard trust. Runs on a temporary root with the compiler and the verifier stubbed (no spec is simulated).

report() (the audit fix, Phase 5.3): every coverage.csv row says how current its evidence is; a schema-4 record is
DONE only when HARDENED (decision 8, gate G11) and PENDING when it passes but waits for the split key or a review."""
import csv
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from house_sim import audit, cli
from house_sim.catalog import read_jsonl, write_jsonl


def candidate(cid, section="S", source="x__examples.json"):
    return {"catalog_id": cid, "status": "CANDIDATE", "section": section, "source_file": source,
            "spec": {"catalog_id": cid}}


class VerifyTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="house_audit_test_"))
        (self.root / "reports").mkdir()
        self.calls = []
        self.records = [candidate("T-aaaaaaaaaaaaaa-01"), candidate("T-bbbbbbbbbbbbbb-01", section="Other")]

        def fake_verify_many(specs, seeds=(), workers=None, progress=None, perception=None, camera=None, gen=None):
            self.calls.append({"ids": [s["catalog_id"] for s in specs], "perception": perception, "camera": camera,
                               "gen": gen})
            return [{"catalog_id": s["catalog_id"], "spec_hash": "h", "passed": gen != 2, "trials": []} for s in specs]
        patches = [mock.patch.object(audit, "compile_specs", lambda root: ([], self.records, {"source_sha256": "s"})),
                   mock.patch.object(audit, "verify_many", fake_verify_many),
                   mock.patch.object(audit, "fingerprint", lambda root: "impl"),
                   mock.patch.object(audit, "report", self.fake_report)]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.reports = 0

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def fake_report(self, root):
        self.reports += 1
        return {"statuses": {}}

    def read(self, name):
        path = self.root / name
        if name.endswith(".jsonl"):
            return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        return json.loads(path.read_text(encoding="utf-8"))

    def test_an_unforced_run_writes_the_catalog_evidence_and_the_coverage(self):
        run = audit.verify(root=self.root, emit=lambda *a, **k: None, workers=1)
        self.assertEqual(self.calls, [{"ids": ["T-aaaaaaaaaaaaaa-01", "T-bbbbbbbbbbbbbb-01"], "perception": None,
                                       "camera": None, "gen": None}])
        self.assertEqual([r["catalog_id"] for r in self.read(audit.EVIDENCE)],
                         ["T-aaaaaaaaaaaaaa-01", "T-bbbbbbbbbbbbbb-01"])
        self.assertNotIn("forced", self.read(audit.EVIDENCE)[0])
        self.assertNotIn("forced", run)
        self.assertEqual(self.reports, 1)
        self.assertFalse((self.root / audit.FORCED_EVIDENCE).exists())
        self.assertNotIn(b"\r\n", (self.root / audit.EVIDENCE_RUN).read_bytes())          # LF reports

    def test_a_forced_generation_is_a_check_beside_the_evidence(self):
        audit.verify(root=self.root, emit=lambda *a, **k: None, workers=1)
        evidence = (self.root / audit.EVIDENCE).read_bytes()
        lines = []
        run = audit.verify(root=self.root, emit=lambda *a, **k: lines.append(a[0]), workers=1, gen=2)
        self.assertEqual(self.calls[-1]["gen"], 2)
        self.assertEqual(run["forced"], {"gen": 2})
        self.assertEqual(run["evidence"], audit.FORCED_EVIDENCE)
        self.assertEqual(run["failed_entries"], ["T-aaaaaaaaaaaaaa-01", "T-bbbbbbbbbbbbbb-01"])
        self.assertEqual((self.root / audit.EVIDENCE).read_bytes(), evidence)        # the catalog evidence is untouched
        self.assertEqual(self.reports, 1)                                            # and so is the coverage
        forced = self.read(audit.FORCED_EVIDENCE)
        self.assertEqual([r["forced"] for r in forced], [{"gen": 2}, {"gen": 2}])
        self.assertEqual(self.read(audit.FORCED_RUN)["forced"], {"gen": 2})
        self.assertIn("Forced check (gen=2)", lines[-1])

    def test_a_narrowed_forced_run_merges_only_with_the_same_forced_mode(self):
        audit.verify(root=self.root, emit=lambda *a, **k: None, workers=1, gen=2)
        audit.verify(root=self.root, emit=lambda *a, **k: None, workers=1, gen=2, only={"T-bbbbbbbbbbbbbb-01"})
        self.assertEqual(self.calls[-1]["ids"], ["T-bbbbbbbbbbbbbb-01"])
        self.assertEqual(len(self.read(audit.FORCED_EVIDENCE)), 2)                   # merged with the same check
        audit.verify(root=self.root, emit=lambda *a, **k: None, workers=1, camera="geometric",
                     only={"T-bbbbbbbbbbbbbb-01"})
        forced = self.read(audit.FORCED_EVIDENCE)
        self.assertEqual([(r["catalog_id"], r["forced"]) for r in forced],
                         [("T-bbbbbbbbbbbbbb-01", {"camera": "geometric"})])           # never mixed with another mode
        audit.verify(root=self.root, emit=lambda *a, **k: None, workers=1, perception="realistic")
        self.assertEqual(self.read(audit.FORCED_RUN)["forced"], {"perception": "realistic"})
        self.assertFalse((self.root / audit.EVIDENCE).exists())

    def test_only_takes_ids_sections_and_files_and_refuses_a_name_that_selects_nothing(self):
        self.records.append(dict(candidate("T-cccccccccccccc-01", section="Unwritten"), status="TODO"))
        for name, ids in (("T-aaaaaaaaaaaaaa-01", ["T-aaaaaaaaaaaaaa-01"]), ("Other", ["T-bbbbbbbbbbbbbb-01"]),
                          ("x__examples.json", ["T-aaaaaaaaaaaaaa-01", "T-bbbbbbbbbbbbbb-01"])):
            audit.verify(root=self.root, emit=lambda *a, **k: None, workers=1, only={name})
            self.assertEqual(self.calls[-1]["ids"], ids)
        before, calls = (self.root / audit.EVIDENCE_RUN).read_bytes(), len(self.calls)
        for typo in ("T-typo-01", "T-cccccccccccccc-01", "Unwritten"):      # a TODO entry has nothing to verify
            with self.assertRaisesRegex(ValueError, typo):
                audit.verify(root=self.root, emit=lambda *a, **k: None, only={"T-aaaaaaaaaaaaaa-01", typo})
        self.assertEqual(((self.root / audit.EVIDENCE_RUN).read_bytes(), len(self.calls)), (before, calls))

    def test_the_cli_passes_gen_and_camera_to_verify(self):
        seen = []

        def fake(**kwargs):
            seen.append(kwargs)
            return {"failed_entries": []}
        with mock.patch.object(audit, "verify", fake):
            self.assertEqual(cli.main(["--verify", "--gen", "2"]), 0)
            self.assertEqual(cli.main(["--verify-only", "T-aaaaaaaaaaaaaa-01", "--camera", "geometric",
                                       "--perception", "realistic"]), 0)
        self.assertEqual((seen[0]["gen"], seen[0]["camera"], seen[0]["perception"]), (2, None, None))
        self.assertEqual((seen[1]["gen"], seen[1]["camera"], seen[1]["perception"], seen[1]["only"]),
                         (None, "geometric", "realistic", {"T-aaaaaaaaaaaaaa-01"}))


class DemoGuardTests(unittest.TestCase):
    """--demo rewrites demos/manifest.json for every section, so without a DONE entry in coverage.csv (a fresh clone
    has none; --report without current evidence marks every entry STUB) it refuses before writing anything."""
    def test_demo_without_a_done_entry_raises_and_writes_nothing(self):
        root = Path(tempfile.mkdtemp(prefix="house_audit_demo_"))
        self.addCleanup(shutil.rmtree, root, True)
        manifest = root / "demos" / "manifest.json"
        manifest.parent.mkdir()
        manifest.write_bytes(b'{"scenarios": []}\n')
        with self.assertRaisesRegex(ValueError, "--verify"):                         # no coverage.csv
            audit.demo(root=root, emit=lambda *a, **k: None)
        (root / "coverage.csv").write_text("id,status\nT-aaaaaaaaaaaaaa-01,STUB\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "--verify"):                         # no DONE row
            audit.demo(root=root, emit=lambda *a, **k: None)
        self.assertEqual(manifest.read_bytes(), b'{"scenarios": []}\n')
        self.assertFalse((root / "demos" / "replays").exists())


NOW, OLD = "a" * 64, "b" * 64
RUN = {"generated_at": "2026-12-01T00:00:00+00:00", "implementation_hash": NOW, "partial": False}
COLUMNS = ["id", "kind", "section", "text", "source_line", "status", "fidelity", "target_fidelity", "family", "title",
           "risk_level", "world", "actions", "spec", "verification", "seeds", "reason", "fidelity_note", "reconstructed",
           "source_file"]


def entry(cid, status="CANDIDATE"):
    spec = {"catalog_id": cid} if status == "CANDIDATE" else None
    return {"catalog_id": cid, "kind": "task", "section": "S", "text": "Do " + cid, "source_line": 1, "status": status,
            "reason": "Authored." if spec else "No authored, verified scenario yet.", "spec": spec, "fidelity": "S",
            "source_file": "x__examples.json" if spec else None}


def legacy(cid, implementation=NOW, passed=True, spec_hash=None):
    return {"catalog_id": cid, "spec_hash": spec_hash or audit.spec_hash({"catalog_id": cid}),
            "implementation_hash": implementation, "passed": passed, "trials": [{"seed": 0, "passed": passed}]}


def hardened(cid, verdict, implementation=NOW, level="full", private=False, passed=None):
    """An evidence record v2; "passed" is strength.level_passes at the full level unless given."""
    passed = verdict in ("HARDENED", "PENDING_GATE", "PENDING_REVIEW") if passed is None else passed
    return dict(legacy(cid, implementation, passed), format="house_ai.verification/2", verdict=verdict, level=level,
                private={"ran": private}, gates={"G1": True, "G3": passed},
                inputs=audit.bound_inputs(cid, audit.spec_hash({"catalog_id": cid})))


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="house_report_test_"))
        self.addCleanup(shutil.rmtree, str(self.root), True)
        for folder in ("catalog", "tasks", "reports"):
            (self.root / folder).mkdir()
        (self.root / "catalog/entries.jsonl").write_text("", encoding="utf-8")       # a real root's layout
        patch = mock.patch.object(audit, "fingerprint", lambda root: NOW)
        patch.start()
        self.addCleanup(patch.stop)

    def report(self, records, proofs, run=RUN):
        write_jsonl(self.root / "tasks/specs.jsonl", records)
        write_jsonl(self.root / audit.EVIDENCE, proofs)
        (self.root / audit.EVIDENCE_RUN).write_text(json.dumps(run), encoding="utf-8")
        summary = audit.report(self.root)
        with (self.root / "coverage.csv").open(encoding="utf-8", newline="") as stream:
            reader = csv.DictReader(stream)
            rows = {r["id"]: r for r in reader}
        self.fields = reader.fieldnames
        return summary, rows

    def test_each_row_says_how_current_its_evidence_is_and_only_hardened_v2_is_done(self):
        cases = {   # id: (evidence record, status, evidence, verdict)
            "legacy-current": (legacy("legacy-current"), "DONE", "current", ""),
            "legacy-code": (legacy("legacy-code", OLD), "STUB", "code-changed", ""),
            "legacy-spec": (legacy("legacy-spec", spec_hash="edited"), "STUB", "spec-changed", ""),
            "legacy-failing": (legacy("legacy-failing", passed=False), "STUB", "failing", ""),
            "unverified": (None, "STUB", "missing", ""),
            "hardened": (hardened("hardened", "HARDENED", private=True), "DONE", "current", "HARDENED"),
            "gate": (hardened("gate", "PENDING_GATE"), "PENDING", "current", "PENDING_GATE"),
            "review": (hardened("review", "PENDING_REVIEW", private=True), "PENDING", "current", "PENDING_REVIEW"),
            "provisional": (hardened("provisional", "PROVISIONAL"), "STUB", "failing", "PROVISIONAL"),
            "quick": (hardened("quick", "PROVISIONAL", level="quick", passed=True), "STUB", "current", "PROVISIONAL"),
            "stale-hardened": (hardened("stale-hardened", "HARDENED", OLD, private=True), "STUB", "code-changed",
                               "HARDENED"),
        }
        _, rows = self.report([entry(cid) for cid in cases] + [entry("todo", "TODO")],
                              [c[0] for c in cases.values() if c[0]])
        self.assertEqual(self.fields, COLUMNS + ["evidence", "evidence_fingerprint", "evidence_date", "verdict"])
        self.assertEqual({cid: (rows[cid]["status"], rows[cid]["evidence"], rows[cid]["verdict"]) for cid in cases},
                         {cid: c[1:] for cid, c in cases.items()})
        self.assertEqual((rows["todo"]["status"], rows["todo"]["evidence"], rows["todo"]["verdict"]), ("TODO", "missing", ""))
        self.assertEqual((rows["legacy-code"]["evidence_fingerprint"], rows["unverified"]["evidence_fingerprint"]),
                         (OLD[:12], ""))
        self.assertIn("split key", rows["gate"]["reason"])
        self.assertIn("accepted review", rows["review"]["reason"])
        self.assertNotIn("split key", rows["review"]["reason"])                       # its private stages ran
        self.assertIn("verdict PROVISIONAL at the quick level", rows["quick"]["reason"])
        self.assertIn("implementation changed since verification", rows["stale-hardened"]["reason"])
        for cid in ("gate", "review", "quick", "stale-hardened"):
            self.assertEqual((rows[cid]["verification"], rows[cid]["fidelity"]), ("False", "unverified"), cid)
        self.assertEqual(rows["hardened"]["verification"], "True")
        pending = sorted(r["id"] for r in read_jsonl(self.root / "reports/pending.jsonl"))
        self.assertEqual(pending, sorted(set(cases) - {"legacy-current", "hardened"} | {"todo"}))

    def test_the_summary_and_the_header_count_stale_done_and_pending_rows(self):
        records = [entry(cid) for cid in ("legacy", "stale", "edited", "hardened", "gate")] + [entry("todo", "TODO")]
        proofs = [legacy("legacy"), legacy("stale", OLD), legacy("edited", spec_hash="edited"),
                  hardened("hardened", "HARDENED", private=True), hardened("gate", "PENDING_GATE")]
        summary, _ = self.report(records, proofs, dict(RUN, implementation_hash=OLD))
        self.assertEqual(summary["statuses"], {"DONE": 2, "STUB": 2, "PENDING": 1, "TODO": 1})
        self.assertEqual((summary["implementation_hash"], summary["evidence_implementation_hash"],
                          summary["evidence_generated_at"]), (NOW, OLD, RUN["generated_at"]))
        self.assertEqual((summary["stale_entries"], summary["done_legacy_verified"], summary["done_hardened"],
                          summary["pending_entries"]), (2, 1, 1, 1))
        self.assertEqual(json.loads((self.root / "reports/coverage_summary.json").read_text(encoding="utf-8")), summary)
        text = (self.root / "reports/COVERAGE.md").read_text(encoding="utf-8")
        self.assertIn("Code fingerprint {}; evidence fingerprint {}, generated {}; 2 rows stale".format(
            NOW[:12], OLD[:12], RUN["generated_at"]), text)
        self.assertIn("DONE 1 legacy-verified + 1 HARDENED; PENDING 1.", text)
        self.assertIn("| Section | DONE | S | G | P-approx | PENDING | STUB | TODO | BLOCKED |", text)
        self.assertIn("| S | 2 | 2 | 0 | 0 | 1 | 2 | 1 | 0 |", text)
        self.assertIn("- gate — PENDING: Do gate (Schema-4 verdict PENDING_GATE", text)
        self.assertIn("- stale — STUB: Do stale (", text)

    def test_the_evidence_date_is_that_of_the_full_run_that_wrote_the_record(self):
        records, proofs = [entry("this-run"), entry("older")], [legacy("this-run"), legacy("older", OLD)]
        _, rows = self.report(records, proofs)
        self.assertEqual((rows["this-run"]["evidence_date"], rows["older"]["evidence_date"]), (RUN["generated_at"], ""))
        _, rows = self.report(records, proofs, dict(RUN, partial=True))   # --verify-only does not list the rows it ran
        self.assertEqual(rows["this-run"]["evidence_date"], "")


if __name__ == "__main__":
    unittest.main()
