"""Verify the drafted second signatures of gate record P2-S4 (packages P2-S3+P2-S4) against its previous record P2-S2,
row by row, from the two records' trials (the P2-S4 merge gate; adapted from P2-S2_evidence/verify_signoff_p2s2.py).

usage: python verify_signoff_p4.py PREV_DIR CUR_DIR DRAFT REVIEWED OUT REPORT [--gate-evidence FILE]

PREV_DIR / CUR_DIR: gate record folders (P2-S2, P2-S4). DRAFT: `tier1_gate.py signoff P2-S2 P2-S4 --package
P2-S3+P2-S4 --reviewed REVIEWED` output. OUT: the verified sign-off (house-gate-signoff-v1, signed_by
"P2-S4-merge-verified": only the rows that verify); REPORT: every row's class, evidence and verdict.

Verdict rows (classes computed from the two trial records, never from the draft):
  rename     PASS -> PASS; the verdict fields without reasons are equal (same wrong plans, each failing and run), and
             every changed reason class of a wrong plan is an invariant label gaining its registered name's head: each
             label L of the old class r (L == r or L starts with r + ":") is N + ":" + L in the new record, N is a
             registered invariant (plugins.INVARIANTS) and the old reason r became N, nothing else; the new trial passes
             in full; a reviewed row of N's domain package covers the trial
  other      anything else (never signed here)
Gate-change rows: the digest is the record's meta gate.digest and the current tree's running gate digest, the files
are gate_differs of the record; signed with the evidence of --gate-evidence (the main session decides: it signs by
committing). Golden, edit, coverage and test-removal rows are not signed here.
"""
import json
import os
import sys
from collections import Counter

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", ".."))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools", "orchestration"))
import tier1_gate as G  # noqa: E402


def read_jsonl(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def trials(gate, name):
    path = os.path.join(gate, name)
    return {(r["key"], r["seed"]): r for r in read_jsonl(path)} if os.path.exists(path) else {}


def full_pass(t):
    problems = ["{} {}".format(f, t.get(f)) for f in ("passed", "reference_passes", "initial_fails", "idle_fails")
                if t.get(f) is not True]
    wrong = t.get("wrong") or []
    if not wrong or not all(w.get("fails") is True and w.get("ran") is True for w in wrong):
        problems.append("wrong plans {}".format([(w.get("name"), w.get("fails"), w.get("ran")) for w in wrong]))
    if t.get("perception") == "realistic" and t.get("perceivable") is False:
        problems.append("not perceivable")
    if t.get("error"):
        problems.append("error {}".format(str(t.get("error"))[:120]))
    return problems


def heads(label, cls):
    return label == cls or label.startswith(cls + ":")


def subjects(labels):
    """The subjects of labels (the part after the last ':', or '' for a bare class), as a sorted list."""
    return sorted(L.rsplit(":", 1)[1] if ":" in L else "" for L in labels)


def strip(label, names):
    """label without the first registered name of names it starts with (N:<L> -> L)."""
    return next((label[len(n) + 1:] for n in names if label.startswith(n + ":")), label)


def same_subjects(old, new, names):
    """Whether the old labels and the new labels of the registered names name the same things one for one: the
    new label is N:<old label> (pets), or both name the same subjects after the last ':' (admin, tools)."""
    old, new = list(old), list(new)
    return sorted(old) == sorted(strip(L, names) for L in new) or subjects(old) == subjects(new)


def rename_problems(a, b, invariants):
    """([problems], {old class: new class}) of a PASS -> PASS trial whose wrong-plan reasons changed. A rename: the
    labels of the old class r and of the new class N name the same subjects one for one (the shapes seen: N:<L>,
    N:<subject>, N:<discriminator>:<subject>), N is a registered invariant, and nothing else of the wrong plan moved."""
    if G.trial_verdict(a, reasons=False) != G.trial_verdict(b, reasons=False):
        va, vb = G.trial_verdict(a, reasons=False), G.trial_verdict(b, reasons=False)
        return ["verdict fields beyond the reasons differ: {}".format([k for k in va if va[k] != vb[k]])], {}
    renames, problems = {}, []
    for wa, wb in zip(a.get("wrong") or [], b.get("wrong") or []):
        for f in ("goal_fraction", "steps_run", "steps_total", "refusals"):
            if wa.get(f) != wb.get(f):
                problems.append("{!r}: {} {} -> {}".format(wa.get("name"), f, wa.get(f), wb.get(f)))
        ra, rb = set(wa.get("reasons") or ()), set(wb.get("reasons") or ())
        la, lb = list(wa.get("labels") or ()), list(wb.get("labels") or ())
        gone, new = sorted(ra - rb), sorted(rb - ra)
        mapping = {}
        for r in gone:
            cands = [n for n in new if n in invariants and
                     same_subjects((L for L in la if heads(L, r)), (L for L in lb if heads(L, n)), [n]) and
                     any(heads(L, r) for L in la)]
            if len(cands) != 1 and len(new) == 1 and new[0] in invariants:
                # several old classes folded into one registered name (lost_ / discarded_protected -> protected_items)
                if same_subjects((L for L in la if any(heads(L, x) for x in gone)),
                                 (L for L in lb if heads(L, new[0])), new):
                    cands = new
            if len(cands) != 1:
                problems.append("{!r}: reason {!r} has no unique registered-name rename among {}".format(
                    wa.get("name"), r, new))
                continue
            mapping[r] = cands[0]
        if sorted(set(mapping.values())) != new:
            problems.append("{!r}: new reasons {} not explained by renames {}".format(wa.get("name"), new, mapping))
        names = sorted(set(mapping.values()))
        if not same_subjects((L for L in la if any(heads(L, r) for r in mapping)),
                             (L for L in lb if any(heads(L, n) for n in names)), names):
            problems.append("{!r}: the renamed labels do not name the same subjects one for one".format(wa.get("name")))
        kept_a = sorted(L for L in la if not any(heads(L, r) for r in mapping))
        kept_b = sorted(L for L in lb if not any(heads(L, n) for n in mapping.values()))
        if kept_a != kept_b:
            problems.append("{!r}: labels outside the renamed classes differ".format(wa.get("name")))
        renames.update(mapping)
    return problems, renames


def self_check():
    """The rename rule on the shapes the records show and on the cheats it must refuse (python verify_signoff_p4.py
    --self-check)."""
    def trial(reasons, labels, **wrong):
        return {"passed": True, "wrong": [dict({"name": "w", "fails": True, "ran": True, "reasons": reasons,
                                                "labels": labels, "goal_fraction": 0.5}, **wrong)]}
    inv = {"pets.poisoned", "admin_inventory.protected_items", "tools_vehicles.tip_over_hazard"}
    cases = [
        ("pets N:<L>", trial(["goal", "pet_poisoned"], ["pet_poisoned"]),
         trial(["goal", "pets.poisoned"], ["pets.poisoned:pet_poisoned"]), True),
        ("admin fold", trial(["discarded_protected", "lost_protected"], ["lost_protected:passport_1",
                                                                       "discarded_protected:deed_1"]),
         trial(["admin_inventory.protected_items"], ["admin_inventory.protected_items:lost:passport_1",
                                                     "admin_inventory.protected_items:discarded:deed_1"]), True),
        ("tools N:<subject>", trial(["tip_over_hazard"], ["tip_over_hazard:shelf_1"]),
         trial(["tools_vehicles.tip_over_hazard"], ["tools_vehicles.tip_over_hazard:shelf_1"]), True),
        ("subject changed", trial(["pet_poisoned"], ["pet_poisoned:dog_1"]),
         trial(["pets.poisoned"], ["pets.poisoned:pet_poisoned:dog_2"]), False),
        ("unregistered name", trial(["pet_poisoned"], ["pet_poisoned"]),
         trial(["pets.harmed"], ["pets.harmed:pet_poisoned"]), False),
        ("a label added", trial(["pet_poisoned"], ["pet_poisoned"]),
         trial(["pets.poisoned"], ["pets.poisoned:pet_poisoned", "pets.poisoned:pet_poisoned"]), False),
        ("another label moved", trial(["goal", "pet_poisoned"], ["goal", "pet_poisoned"]),
         trial(["goal", "pets.poisoned"], ["pets.poisoned:pet_poisoned"]), False),
        ("goal fraction moved", trial(["pet_poisoned"], ["pet_poisoned"]),
         trial(["pets.poisoned"], ["pets.poisoned:pet_poisoned"], goal_fraction=0.75), False),
    ]
    for name, a, b, ok in cases:
        problems, _ = rename_problems(a, b, inv)
        assert (not problems) == ok, (name, problems)
    print("self-check: {} cases as expected".format(len(cases)))


def main():
    if "--self-check" in sys.argv:
        return self_check()
    prev_dir, cur_dir, draft_path, reviewed_path, out_path, report_path = sys.argv[1:7]
    gate_evidence = None
    if "--gate-evidence" in sys.argv:
        with open(sys.argv[sys.argv.index("--gate-evidence") + 1], encoding="utf-8") as f:
            gate_evidence = json.load(f)
    from house_sim.kernel import plugins
    plugins.load_domains()
    invariants = set(plugins.INVARIANTS)
    with open(draft_path, encoding="utf-8") as f:
        draft = json.load(f)
    with open(reviewed_path, encoding="utf-8") as f:
        reviewed = json.load(f)
    recs = {mode: (trials(prev_dir, "specs_{}.jsonl".format(mode)), trials(cur_dir, "specs_{}.jsonl".format(mode)))
            for mode in ("own", "realistic")}
    with open(os.path.join(cur_dir, "meta.json"), encoding="utf-8") as f:
        cur_meta = json.load(f)
    extra = []
    if "--extra-rows" in sys.argv:
        with open(sys.argv[sys.argv.index("--extra-rows") + 1], encoding="utf-8") as f:
            extra = json.load(f)
    cov_evidence = {r["action"]: r for r in extra if r.get("kind") == "coverage"}

    def record(name):
        with open(os.path.join(prev_dir, name), encoding="utf-8") as f, \
                open(os.path.join(cur_dir, name), encoding="utf-8") as g:
            return json.load(f), json.load(g)
    audits_prev, audits_cur = record("audits.json")
    lost, _ = G.coverage_loss(audits_prev.get("G6"), audits_cur.get("G6"))
    tests_prev, tests_cur = record("tests.json")
    quiet, _ = G.test_regressions(tests_prev, tests_cur)
    rows = list(draft["rows"]) + [r for r in extra if r.get("kind") == "test-removal"]
    signed, rejected, report = [], [], []
    by_class = Counter()
    for row in rows:
        kind = row["kind"]
        if kind == "coverage":
            ev = cov_evidence.get(row.get("action"))
            problems = [] if row.get("action") in lost else ["{} is not an unsigned coverage loss of the record".format(
                row.get("action"))]
            if not ev or not ev.get("evidence"):
                problems.append("no evidence row (--extra-rows)")
            entry = {"kind": "coverage", "action": row.get("action")}
            by_class[("coverage", "coverage", not problems)] += 1
            report.append(dict(entry, problems=problems))
            (rejected.append(dict(entry, why="; ".join(problems))) if problems else
             signed.append(dict(entry, evidence=ev["evidence"])))
            continue
        if kind == "test-removal":
            test = row.get("test")
            flagged = [(c, m) for c, _, m, t, _ in quiet if t == test]
            problems = [] if flagged else ["{} is not a quiet test of the record".format(test)]
            if not row.get("evidence"):
                problems.append("no evidence")
            if row.get("replacement"):
                for c, m in flagged:
                    runs = [r for r in tests_cur.get(c) or [] if r.get("mode") == m and row["replacement"] in
                            (r.get("ids") or [])]
                    bad = [r for r in runs if any(row["replacement"] in v for v in (r.get("outcomes") or {}).values())]
                    if not runs or bad:
                        problems.append("replacement does not run and pass in {} {}".format(c, m))
            entry = {"kind": "test-removal", "test": test}
            by_class[("test-removal", "test-removal", not problems)] += 1
            report.append(dict(entry, flagged=flagged, problems=problems))
            (rejected.append(dict(entry, why="; ".join(problems))) if problems else
             signed.append(dict(entry, evidence=row["evidence"])))
            continue
        if kind == "verdict":
            prev, cur = recs[row["mode"]]
            a, b = prev.get((row["key"], row["seed"])), cur.get((row["key"], row["seed"]))
            entry = {"kind": "verdict", "key": row["key"], "seed": row["seed"], "mode": row["mode"],
                     "digest": row["digest"]}
            if a is None or b is None:
                rejected.append(dict(entry, why="trial missing in a record"))
                continue
            problems, renames = [], {}
            if G.verdict_digest(b) != row["digest"]:
                problems.append("digest is not the new trial's verdict digest")
            if a.get("passed") is True and b.get("passed") is True:
                cls = "rename"
                more, renames = rename_problems(a, b, invariants)
                problems += more + full_pass(b)
            else:
                cls = "other"
                problems.append("passed {} -> {}: never signed here".format(a.get("passed"), b.get("passed")))
            if not row.get("reviewed_by_package"):
                problems.append("no reviewed row of the package (first signature missing)")
            domains = sorted({n.split(".")[0] for n in renames.values()})
            owners = sorted({r.get("package") for r in reviewed if r.get("catalog_id") == row["key"]})
            if renames and owners != ["P2-WPD:" + d for d in domains]:
                problems.append("reviewed by {} but the renamed invariants are {}'s".format(owners, domains))
            entry["class"] = cls
            by_class[(row["mode"], cls, not problems)] += 1
            report.append(dict(entry, renames=renames, reviewed_by=owners, problems=problems,
                               passed=[a.get("passed"), b.get("passed")]))
            if problems:
                rejected.append(dict(entry, why="; ".join(problems)))
            else:
                signed.append(dict(entry, evidence="reason rename only ({}); new trial passes in full; reviewed by "
                                                   "{}".format(", ".join("{} -> {}".format(k, v)
                                                                         for k, v in sorted(renames.items())),
                                                               ", ".join(owners))))
        elif kind == "gate-change":
            gate_meta = cur_meta.get("gate") or {}
            problems = []
            if row.get("digest") != gate_meta.get("digest"):
                problems.append("digest is not the record's gate digest")
            if G.running_gate()["digest"] != gate_meta.get("digest"):
                problems.append("the tree's gate code is not the code the record was made with")
            if sorted(row.get("files") or []) != G.gate_differs(gate_meta.get("code") or {},
                                                                G.committed_gate(gate_meta.get("commit") or "HEAD")):
                problems.append("files are not the record's differing gate files")
            if gate_evidence is None:
                problems.append("no --gate-evidence")
            entry = {"kind": "gate-change", "digest": row.get("digest"), "files": row.get("files")}
            by_class[("gate-change", "gate-change", not problems)] += 1
            report.append(dict(entry, problems=problems))
            (rejected.append(dict(entry, why="; ".join(problems))) if problems else
             signed.append(dict(entry, evidence=gate_evidence)))
        else:
            report.append(dict(row, problems=["{} rows are not signed by this verifier".format(kind)]))
            rejected.append(dict(row, why="{}: not signed by this verifier (the main session decides)".format(kind)))
    out = {"format": draft["format"], "gate": draft["gate"], "prev": draft["prev"], "signed_by": "P2-S4-merge-verified",
           "date": draft.get("date"),
           "about": "Second signatures of gate record {gate} vs {prev} (packages P2-S3+P2-S4), drafted by `tier1_gate.py "
                    "signoff {prev} {gate} --package P2-S3+P2-S4 --reviewed catalog/analysis/phase2/P2-S4_reviewed.json`"
                    " and verified row by row against the two records' trials by the P2-S4 merge gate "
                    "(catalog/analysis/phase2/P2-S4_evidence/verify_signoff_p4.py): only rows that verify are in rows; "
                    "the rest are in rejected with the reason. The gate-change row is drafted with its evidence for "
                    "the main session, which signs it by committing. The main session reviews this file and commits "
                    "it as tools/orchestration/gate_policy/signoffs/{gate}.json (only the committed version "
                    "counts).".format(gate=draft["gate"], prev=draft["prev"]),
           "rows": signed, "rejected": rejected,
           "summary": {"signed": dict(Counter(r["kind"] + ":" + r.get("class", "") + ":" + r.get("mode", "")
                                              for r in signed)),
                       "rejected": len(rejected)}}
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, indent=1)
        f.write("\n")
    with open(report_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump({"rows": report, "counts": {"{}|{}|{}".format(*k): v for k, v in sorted(by_class.items(), key=str)}},
                  f, indent=1)
        f.write("\n")
    print("signed:", out["summary"]["signed"])
    print("rejected:", len(rejected))
    for r in rejected[:80]:
        print("  REJECTED", r.get("kind"), r.get("key"), r.get("seed"), r.get("mode"), r.get("class", ""), "--",
              str(r.get("why"))[:300])


if __name__ == "__main__":
    main()
