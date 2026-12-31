"""Spec checks with a hash-chained check log (REVIEW_REPORT H15 ORCHESTRATOR-VERIFY, 4.6; P4 A3). CI's spec sample.

No author certifies their own specs: this tool runs the check after every authoring or review step, and the batch's
verdict is what the tool recorded, not the author's own `verified_passing` list (`--claimed`).

usage:
  python tools/run_check.py run FILE [FILE ...] | --all [--ids ID ...] [--shard I/N] [--seeds S ...] [--workers N]
             [--level quick|standard|full] [--perception oracle|realistic] [--camera room|geometric] [--gen 1|2]
             [--claimed ID ... | --claimed-file FILE] [--role ROLE] [--agent LABEL] [--batch LABEL]
             [--log PATH] [--json OUT] [--allowlist]
  python tools/run_check.py extra FILE [FILE ...] | --all [--ids ID ...] [--shard I/N] [--seeds S ...] [--workers N]
             [--json OUT]
  python tools/run_check.py verify [--log PATH] [--rerun N] [--workers N]
  python tools/run_check.py show [--log PATH] [--last N]

`run` verifies every spec of the files (house_sim.tasks.verify.verify_many: initial, idle, reference and wrong plans
on every seed, each spec in its own perception and camera mode unless forced, exactly what `python -m house_sim
--check` does), then appends one entry to the check log (default catalog/review/check_log/orchestrator.jsonl):

  {"format", "seq", "prev" (the previous entry's digest), "date", "role", "agent", "batch",
   "files": [{"path", "sha256", "specs"}], "options": {"seeds", "perception", "camera", "gen", "ids"[, "shard"]},
   "code": {"code_fingerprint", "harness_fingerprint", "actions_fingerprint"}, "python", "platform",
   "results": [{"catalog_id", "file", "spec_hash", "verdict": "pass" | "fail", "failing_seeds", "reasons"}],
   "passing", "failing", "claimed", "mismatch": {"claimed_not_passing", "passing_not_claimed"}, "wall_s",
   "workers", "digest"}

A schema-4 spec (docs/design/VERIFY_HARDENING.md 5, 19, 24) is verified at `--level` (default standard, what the authoring
wave's check is; the legacy specs of a file are checked as before, the level does not touch them). Its result line is
read from its evidence record v2, never from the author's words:

  {"catalog_id", "file", "spec_hash", "schema": 4, "level", "verdict": "pass" | "fail", "hardening": "HARDENED" |
   "PENDING_REVIEW" | "PENDING_GATE" | "PROVISIONAL" | "FAIL", "level_passes", "score", "gates", "failing_seeds",
   "unmet", "reasons"}

"verdict" is "pass" exactly when the gates of the level pass (strength.level_passes: every gate of the quick level, at
standard and full the verdicts PENDING_GATE, PENDING_REVIEW and HARDENED), so the claimed-vs-passing mismatch reads the
same way for both schemas; an author claiming a spec is done needs the same pass from the tool. The private stages never
run on an authoring machine, so HARDENED appears only at the full level with the split key. The entry records the
level, and `verify --rerun` re-runs a schema-4 entry at it and compares verdict, hardening verdict and level_passes.
With --seeds (CI's sample, --seeds 41) a schema-4 run is a debugging run that never rises above PROVISIONAL, so there
"verdict" is the bar legacy specs meet on those seeds: gates G1 and G2 hold (the reference passes in every mode the
spec runs; initial, idle and every wrong plan fail, each wrong plan for an expected label and attributed). The line
then has "judged_on": ["G1", "G2"], and its hardening verdict and level_passes are information. G1 and G2 are decided
by stages S0-S4 (the core trials and the wrong plans), which every level runs alike; standard adds S5 (the batteries),
which on forced seeds is information only. So with --seeds the default level is quick (FORCED_LEVEL; an explicit
--level still wins): the verdict is the same and the battery's cost is saved (tests/test_ci_tools.py and
tests/slow_spec_sample.py compare the two levels). A schema-4 spec is DONE only with a HARDENED record
(house_sim.audit); passing CI does not make it DONE.
--shard I/N (CI's sharded spec sample) checks every N-th spec of the list from the I-th (after --ids), so shards 1..N
of one list are disjoint and together check every spec once; the entry records the shard and `verify --rerun` re-runs
the same part.

`extra` looks where `run` does not: idle and every wrong plan of the legacy specs on public seeds outside the five
verification seeds (default house_sim.tasks.seeds.extra_seeds), without the references. It prints one "PASSES <id>
seed <n>  <plan>" line for each that meets the goal there and exits 1 if there is one: the spec's owner decides whether
the spec is loose, the plan does not make its mistake in that house, or doing nothing is enough there (the harness
leaves such an episode out by itself). Nothing goes into the check log: it judges no spec's own verdict.
.github/workflows/extra-seeds.yml runs it weekly on ten new seeds.

`digest` is the sha256 of the entry's canonical JSON without it, and `prev` chains every entry to the one before,
so an entry edited, removed or inserted after the fact breaks the chain (`verify`), except that entries cut from the
end leave a chain that is intact: compare the last seq and digest with those of the summary line a caller kept. The
chain is evidence of what the tool recorded, not of who ran it: `verify --rerun N` re-runs the last N entries whose
files and code are unchanged and fails when a verdict differs, which is what makes a fabricated entry useless. The
last line printed is a one-line JSON summary (log, seq, digest, passing, failing, mismatch) for a calling script to
keep verbatim.
Exit status: 0 when every checked spec passes and the claimed list (when given) matches; 1 otherwise; 2 on usage.
--allowlist (CI's spec sample; phase-1 red team): a spec whose every failing seed is excused by an entry of the
committed allowlist (tests/data/known_failing.json, read from git HEAD: load_known_failing) is listed under
"allowlisted" and does not fail the run, so a red CI means a new regression; "failing" still lists it.

The per-domain check log of docs/design/VERIFY_HARDENING.md 12.4 (written by --check / --verify themselves) lives in
the same folder under its own file names; this log records this tool's runs.

Stdlib only; Python 3.9+. No network.
"""
import argparse
import glob
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_LOG = "catalog/review/check_log/orchestrator.jsonl"
FORMAT = "house-check-log-v1"
LOCK_WAIT_S = 120.0
TRIAL_FLAGS = ("initial_fails", "idle_fails", "reference_passes", "wrong_fails", "wrong_ran")
DEFAULT_LEVEL = "standard"      # the authoring check of a schema-4 spec (VERIFY_HARDENING 5.3, 24 item 2)
FORCED_LEVEL = "quick"          # with --seeds: S0-S4 decide G1 and G2, the only gates judged there
GATE_NAMES = ("G1", "G2", "G3", "G4", "G5", "G6", "G7", "G8", "G9")
CI_GATES = ("G1", "G2")         # a schema-4 spec's verdict on forced seeds: the legacy bar (core, wrong plans)
KNOWN_FAILING = "tests/data/known_failing.json"
KNOWN_FAILING_FORMAT = "house-gate-known-failing-v1"


def now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def canonical(entry):
    """The bytes an entry's digest covers: its JSON without "digest", keys sorted, no spaces."""
    body = {k: v for k, v in entry.items() if k != "digest"}
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str).encode("utf-8")


def entry_digest(entry):
    return hashlib.sha256(canonical(entry)).hexdigest()


def file_sha(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def rel(path, root=ROOT):
    path = Path(path).resolve()
    try:
        return path.relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def read_log(path):
    """Every entry of a check log, in order ([] when it does not exist). A line that is no JSON object is returned as
    {"_unreadable": line} so that verify reports it."""
    entries = []
    try:
        with open(path, encoding="utf-8") as stream:
            for line in stream:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except ValueError:
                    entry = None
                entries.append(entry if isinstance(entry, dict) else {"_unreadable": line[:200]})
    except OSError:
        pass
    return entries


class LogLock:
    """An exclusive lock file beside the log (O_EXCL), so concurrent runs append to one unbroken chain."""

    def __init__(self, log_path, wait_s=LOCK_WAIT_S):
        self.path = Path(str(log_path) + ".lock")
        self.wait_s = wait_s

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        start = time.monotonic()
        while True:
            try:
                fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, str(os.getpid()).encode("ascii"))
                os.close(fd)
                return self
            except FileExistsError:
                if time.monotonic() - start > self.wait_s:
                    raise SystemExit("check log is locked ({}); remove the lock file if no run is active".format(
                        self.path))
                time.sleep(0.2)

    def __exit__(self, *exc):
        try:
            self.path.unlink()
        except OSError:
            pass
        return False


def append_entry(log_path, entry):
    """Chain `entry` to the log's last entry (seq, prev), seal it with its digest and append it (LF, one line)."""
    log_path = Path(log_path)
    with LogLock(log_path):
        entries = read_log(log_path)
        last = entries[-1] if entries else None
        entry = dict(entry)
        entry["seq"] = (int(last.get("seq", len(entries) - 1)) + 1) if isinstance(last, dict) and \
            "_unreadable" not in last else len(entries)
        entry["prev"] = last.get("digest") if isinstance(last, dict) else None
        entry["digest"] = entry_digest(entry)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(log_path, "a", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(entry, sort_keys=True, default=str) + "\n")
    return entry


def verify_chain(entries):
    """Problems of a log's chain: unreadable lines, digests that do not match their entry, broken prev links and
    sequence gaps. [] when intact."""
    problems, prev = [], None
    for i, entry in enumerate(entries):
        if "_unreadable" in entry:
            problems.append("line {}: not an entry (no JSON object)".format(i + 1))
            prev = None
            continue
        if entry.get("digest") != entry_digest(entry):
            problems.append("entry {} (seq {}): digest does not match its content (edited after it was written)".format(
                i + 1, entry.get("seq")))
        if entry.get("prev") != prev:
            problems.append("entry {} (seq {}): prev does not chain to the entry before (removed, inserted or "
                            "reordered entries)".format(i + 1, entry.get("seq")))
        if entry.get("seq") != i:
            problems.append("entry {}: seq {} where {} was expected".format(i + 1, entry.get("seq"), i))
        prev = entry.get("digest")
    return problems


def load_files(paths):
    """[(file record, [(spec, file name)])] for the given spec files ({"specs": [...]} or a list)."""
    out = []
    for path in paths:
        with open(path, encoding="utf-8") as stream:
            data = json.load(stream)
        specs = data.get("specs", []) if isinstance(data, dict) else data
        out.append(({"path": rel(path), "sha256": file_sha(path), "specs": len(specs)},
                    [(spec, Path(path).name) for spec in specs]))
    return out


def trial_reasons(trial):
    """One short reason for a failing trial (what --check and audit print)."""
    if trial.get("error"):
        return "seed {}: {}".format(trial.get("seed"), str(trial["error"])[:160])
    parts = [k for k in TRIAL_FLAGS if not trial.get(k)]
    detail = (trial.get("wrong_not_run") or [None])[0] or trial.get("reference_error") or \
        trial.get("reference_failures") or trial.get("perceivability_gaps") or trial.get("dialogue_lint") or ""
    return "seed {}: {} {}".format(trial.get("seed"), ",".join(parts), str(detail)[:200]).strip()


def code_fingerprints():
    from house_sim import audit
    from house_sim.kernel.engine import actions_fingerprint
    out = {"actions_fingerprint": actions_fingerprint()}
    try:
        out["code_fingerprint"] = audit.fingerprint()
        out["harness_fingerprint"] = audit.harness_fingerprint()
    except Exception as exc:  # noqa: BLE001  (recorded, never hidden)
        out["fingerprint_error"] = "{}: {}".format(type(exc).__name__, exc)
    return out


def hardened_result(record, name, level, forced=False):
    """The log line of a schema-4 spec, from its evidence record v2 (the verdict and whether the level's gates pass).
    On forced seeds (CI's sample) the verdict is CI's bar, the one legacy specs meet there: G1 and G2 hold on those
    seeds (the reference passes in every mode it ran; initial, idle and every wrong plan fail, each wrong plan for an
    expected label and attributed). A forced run is never above PROVISIONAL, so its hardening verdict and level_passes
    are recorded as information only; DONE still needs a HARDENED record."""
    from house_sim.tasks import strength
    gates = record.get("gates") or {}
    passes = strength.level_passes(record, level)
    ok = all(gates.get(g) is True for g in CI_GATES) if forced else passes
    hardening = record.get("verdict") or "FAIL"
    trials = record.get("trials") or []
    failing = sorted({t.get("seed") for t in trials if isinstance(t, dict) and not t.get("passed", True)},
                     key=lambda seed: (str(type(seed)), seed if seed is not None else 0))
    lint = [p for p in record.get("lint") or [] if isinstance(p, dict) and p.get("severity") == "error"]
    unmet = sorted(r.get("id") for r in (record.get("battery") or {}).get("runs") or []
                   if isinstance(r, dict) and r.get("outcome") in ("passes", "fails_other", "unrealised", "void"))
    reasons = []
    failed_gates = [g for g in GATE_NAMES if gates.get(g) is False]
    if not ok or hardening == "FAIL":
        reasons.append("{}: gates failing {}".format(hardening, ",".join(failed_gates) or "none"))
    if forced and not ok:
        reasons += ["G1 seed {} {}: {}".format(f.get("seed"), f.get("mode"), "; ".join(f.get("why") or ()))[:300]
                    for f in (record.get("core") or {}).get("failing") or ()][:3]
        reasons += ["G2 " + str(w)[:300] for w in (record.get("wrong_summary") or {}).get("why") or ()][:3]
    reasons += ["{} {}".format(p.get("id"), str(p.get("message"))[:160]) for p in lint[:3]]
    reasons += ["harness: {}".format(str(e)[:160]) for e in strength.harness_errors(record)[:2]]
    out = {"catalog_id": record.get("catalog_id"), "file": name, "spec_hash": record.get("spec_hash"),
           "schema": record.get("schema"), "level": level, "verdict": "pass" if ok else "fail",
           "hardening": hardening, "level_passes": bool(passes), "score": (record.get("strength") or {}).get("score"),
           "gates": {g: gates.get(g) for g in GATE_NAMES}, "failing_seeds": failing, "unmet": unmet[:40],
           "reasons": reasons[:6], "debug": record.get("debug")}
    if forced:
        out["judged_on"] = list(CI_GATES)
    return out


def parse_shard(text):
    """"I/N" -> (I, N), 1 <= I <= N: the part of the spec list --shard checks (shard_of)."""
    match = re.fullmatch(r"(\d+)/(\d+)", str(text).strip())
    if not match or not 1 <= int(match.group(1)) <= int(match.group(2)):
        raise argparse.ArgumentTypeError("--shard is I/N with 1 <= I <= N (e.g. 2/6), not {!r}".format(text))
    return int(match.group(1)), int(match.group(2))


def shard_of(items, shard):
    """Shard (I, N) of `items`: every N-th item from the I-th, in order (round robin, so a file's specs spread over the
    shards). Shards 1..N partition the list exactly. None: every item."""
    if not shard:
        return list(items)
    index, count = shard
    return list(items)[index - 1::count]


def check(paths, seeds=None, workers=None, perception=None, camera=None, gen=None, ids=None, level=None, shard=None):
    """Verify the specs of `paths` now (only shard (I, N) of them when given: shard_of). Returns (files, results,
    options): per-spec verdicts in file order. Legacy specs run on `seeds` as before; schema-4 specs at `level`
    (default standard), with `seeds` only when given (a debugging run the record marks, never above PROVISIONAL,
    judged on G1 and G2 there: hardened_result; its default level is then FORCED_LEVEL)."""
    sys.path.insert(0, str(ROOT))
    from house_sim.tasks.verify import SEEDS, is_hardened, verify_many
    files = load_files(paths)
    specs = [(spec, name) for _, items in files for spec, name in items]
    if ids:
        wanted = set(ids)
        specs = [(spec, name) for spec, name in specs if spec.get("catalog_id") in wanted]
    specs = shard_of(specs, shard)
    forced = tuple(seeds) if seeds else None
    seeds = forced or SEEDS
    level = level or (FORCED_LEVEL if forced else DEFAULT_LEVEL)
    kwargs = {"seeds": seeds, "workers": workers, "perception": perception, "camera": camera}
    if gen is not None:
        kwargs["gen"] = gen
    schema4 = any(is_hardened(spec) for spec, _ in specs)
    if schema4:
        kwargs["level"] = level
        if forced:
            kwargs["hard_seeds"] = list(forced)
    records = verify_many([spec for spec, _ in specs], **kwargs) if specs else []
    results = []
    for (spec, name), record in zip(specs, records):
        if is_hardened(spec):
            results.append(hardened_result(record, name, level, forced=bool(forced)))
            continue
        failing = [t.get("seed") for t in record.get("trials", []) if not t.get("passed")]
        results.append({"catalog_id": record.get("catalog_id"), "file": name, "spec_hash": record.get("spec_hash"),
                        "verdict": "pass" if record.get("passed") else "fail", "failing_seeds": failing,
                        "reasons": [trial_reasons(t) for t in record.get("trials", []) if not t.get("passed")][:5]})
    options = {"seeds": list(seeds), "perception": perception, "camera": camera, "gen": gen,
               "ids": sorted(ids) if ids else None}
    if shard:
        options["shard"] = "{}/{}".format(*shard)
    if schema4:
        options["level"] = level
        options["schema4_seeds_forced"] = bool(forced)
    return [f for f, _ in files], results, options


def mismatch_of(results, claimed):
    if claimed is None:
        return None
    passing = {r["catalog_id"] for r in results if r["verdict"] == "pass"}
    claimed = set(claimed)
    return {"claimed_not_passing": sorted(claimed - passing), "passing_not_claimed": sorted(passing - claimed)}


def summary_line(entry, log_path):
    mismatch = entry.get("mismatch")
    unexcused = [c for c in entry["failing"] if c not in set(entry.get("allowlisted") or ())]
    return json.dumps({"log": rel(log_path), "seq": entry["seq"], "digest": entry["digest"],
                       "passing": len(entry["passing"]), "failing": entry["failing"],
                       "allowlisted": entry.get("allowlisted") or [], "level": (entry.get("options") or {}).get("level"),
                       "hardening": {r["catalog_id"]: r["hardening"] for r in entry.get("results") or []
                                     if r.get("hardening")},
                       "mismatch": mismatch, "ok": not unexcused and not (
                           mismatch and (mismatch["claimed_not_passing"] or mismatch["passing_not_claimed"]))},
                      sort_keys=True)


def committed_json(root, rel):
    """(data or None, note) of a file as committed at git HEAD of `root`: a working-tree edit does not count until it is
    committed. Where git or the commit has no such file (an export, before the first commit), None: an uncommitted
    file is never trusted."""
    root = Path(root)
    try:
        show = subprocess.run(["git", "-C", str(root), "show", "HEAD:" + rel], capture_output=True)
    except OSError:
        show = None
    if show is not None and show.returncode == 0:
        note = "committed at HEAD"
        try:
            if (root / rel).read_bytes().replace(b"\r\n", b"\n") != show.stdout.replace(b"\r\n", b"\n"):
                note += " (working-tree edits ignored until committed)"
        except OSError:
            note += " (deleted in the working tree; the committed version counts)"
        try:
            return json.loads(show.stdout.decode("utf-8")), note
        except ValueError as exc:
            return None, "unreadable committed file ({})".format(exc)
    if (root / rel).exists():
        return None, "NOT COMMITTED: the working-tree file is ignored until committed"
    return None, "no file"


def _short(value, n):
    text = value if isinstance(value, str) else json.dumps(value, sort_keys=True, default=str)
    return text if len(text) <= n else text[:n] + "..."


def load_known_failing(root=ROOT, today=None):
    """The dated allowlist (KNOWN_FAILING) as committed (committed_json): {"entries": usable entries, "expired": [...],
    "invalid": [(entry, why)], "note"}. An entry is {"kind": "spec", "catalog_id", "seeds": [..] or "all", "mode": "own"
    | "realistic" | "both" (default own), ...} with "owner", "expires" (YYYY-MM-DD; the entry excuses nothing after that
    day) and "reason". Entries of kind "test" or "skip" ({"test": "tests.test_x.Class[.test_name]"}) are validated the
    same way; spec_allowed reads only kind "spec"."""
    today = today or datetime.now(timezone.utc).date().isoformat()
    data, note = committed_json(root, KNOWN_FAILING)
    out = {"entries": [], "expired": [], "invalid": [], "note": note}
    if data is None:
        return out
    if not isinstance(data, dict) or data.get("format") != KNOWN_FAILING_FORMAT:
        out["invalid"].append((_short(data, 120), "not a {} file".format(KNOWN_FAILING_FORMAT)))
        return out
    for entry in data.get("entries") or []:
        if not isinstance(entry, dict):
            out["invalid"].append((_short(entry, 120), "not an object"))
            continue
        missing = [k for k in ("kind", "owner", "expires", "reason") if not entry.get(k)]
        what = {"test": "test", "spec": "catalog_id", "skip": "test"}.get(entry.get("kind"))
        if what is None:
            missing.append("kind test|spec|skip")
        elif not entry.get(what):
            missing.append(what)
        if not missing and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(entry["expires"])):
            missing.append("expires as YYYY-MM-DD")
        if missing:
            out["invalid"].append((_short(entry, 160), "missing " + ", ".join(missing)))
        elif str(entry["expires"]) < today:
            out["expired"].append(entry)
        else:
            out["entries"].append(entry)
    return out


def spec_allowed(allow, catalog_id, seed, mode):
    """The allowlist entry excusing a failing spec trial (mode "own" or "realistic"), or None."""
    for entry in (allow or {}).get("entries", []):
        if entry.get("kind") != "spec" or entry.get("catalog_id") != catalog_id:
            continue
        seeds = entry.get("seeds", "all")
        if seeds not in ("all", "*") and not (isinstance(seeds, list) and seed in seeds) and seeds != seed:
            continue
        if entry.get("mode", "own") in ("both", mode):
            return entry
    return None


def allowlisted(results, perception=None, allow=None):
    """Catalog ids of failing results whose every failing seed the committed allowlist excuses (kind "spec", mode
    "own", or "realistic" when the run forced realistic perception): load_known_failing (`allow`: an already loaded
    allowlist)."""
    if allow is None:
        allow = load_known_failing()
    mode = "realistic" if perception == "realistic" else "own"
    return sorted(r["catalog_id"] for r in results if r["verdict"] != "pass" and r["failing_seeds"] and
                  all(spec_allowed(allow, r["catalog_id"], seed, mode) for seed in r["failing_seeds"]))


def cmd_run(args):
    paths = sorted(glob.glob(str(ROOT / "tasks" / "authored" / "*.json"))) if args.all else list(args.files or [])
    if not paths:
        print("run: name spec files or --all", file=sys.stderr)
        return 2
    missing = [p for p in paths if not Path(p).is_file()]
    if missing:
        print("run: no such file: " + ", ".join(missing), file=sys.stderr)
        return 2
    known = {spec.get("catalog_id") for _, items in load_files(paths) for spec, _ in items}
    unknown = sorted(set(args.ids or ()) - known)
    if unknown or not known:           # a check of nothing is no pass (an empty --shard of real specs is legal)
        print("run: " + ("no spec with the id " + ", ".join(unknown) if unknown else "no spec") + " in the files",
              file=sys.stderr)
        return 2
    claimed = None
    if args.claimed_file:
        with open(args.claimed_file, encoding="utf-8") as stream:
            data = json.load(stream)
        claimed = list(data.get("verified_passing", data) if isinstance(data, dict) else data)
    elif args.claimed is not None:
        claimed = list(args.claimed)
    sys.path.insert(0, str(ROOT))
    from house_sim.kernel.plugins import load_domains
    load_domains()
    start = time.perf_counter()
    files, results, options = check(paths, args.seeds, args.workers, args.perception, args.camera, args.gen, args.ids,
                                    args.level, args.shard)
    entry = {"format": FORMAT, "date": now_iso(), "role": args.role, "agent": args.agent, "batch": args.batch,
             "files": files, "options": options, "code": code_fingerprints(),
             "python": platform.python_version(), "platform": platform.platform(),
             "results": results, "passing": sorted(r["catalog_id"] for r in results if r["verdict"] == "pass"),
             "failing": sorted(r["catalog_id"] for r in results if r["verdict"] != "pass"),
             "claimed": sorted(claimed) if claimed is not None else None,
             "mismatch": mismatch_of(results, claimed), "wall_s": round(time.perf_counter() - start, 1),
             "workers": args.workers}
    if args.allowlist:
        entry["allowlisted"] = allowlisted(results, args.perception)
    log_path = Path(args.log) if args.log else ROOT / DEFAULT_LOG
    entry = append_entry(log_path, entry)
    for r in results:
        print("{} {}{}{}{}{}".format("PASS" if r["verdict"] == "pass" else "FAIL", r["catalog_id"],
                                     "  {} on the forced seeds {};".format(
                                         " and ".join(r["judged_on"]), "hold" if r["verdict"] == "pass" else "fail")
                                     if r.get("judged_on") else "",
                                     "  the {} gates {}: verdict {}, score {}{}".format(
                                         r["level"], "hold" if r.get("level_passes") else "fail", r["hardening"],
                                         r.get("score"), " (information)" if r.get("judged_on") else "")
                                     if r.get("hardening") else "",
                                     "" if r["verdict"] == "pass" else "  " + "; ".join(r["reasons"][:2]),
                                     " (allowlisted)" if r["catalog_id"] in (entry.get("allowlisted") or ()) else ""))
    mismatch = entry["mismatch"]
    if mismatch and (mismatch["claimed_not_passing"] or mismatch["passing_not_claimed"]):
        print("MISMATCH with the claimed list: claimed but not passing {}; passing but not claimed {}".format(
            mismatch["claimed_not_passing"], mismatch["passing_not_claimed"]))
    if args.json:
        Path(args.json).write_text(json.dumps(entry, indent=1, sort_keys=True), encoding="utf-8")
    line = summary_line(entry, log_path)
    print(line)
    return 0 if json.loads(line)["ok"] else 1


def cmd_extra(args):
    """Idle and the wrong plans of the legacy specs on extra public seeds (tasks/verify.py unearned)."""
    sys.path.insert(0, str(ROOT))
    from house_sim.eval.splits import is_private_seed
    from house_sim.kernel.plugins import load_domains
    from house_sim.tasks import seeds as seeds_mod, verify
    paths = sorted(glob.glob(str(ROOT / "tasks" / "authored" / "*.json"))) if args.all else args.files
    seeds = args.seeds or seeds_mod.extra_seeds()
    if not paths or any(is_private_seed(seed) for seed in seeds):
        print("extra: name spec files or --all, and public seeds only", file=sys.stderr)
        return 2
    specs = [spec for _, items in load_files(paths) for spec, _ in items if not verify.is_hardened(spec)]
    missing = sorted(set(args.ids or ()) - {s["catalog_id"] for s in specs})
    specs = shard_of([s for s in specs if not args.ids or s["catalog_id"] in args.ids], args.shard)
    if missing or not specs:
        print("extra: no legacy spec to check{}".format(": " + ", ".join(missing) if missing else ""), file=sys.stderr)
        return 2
    if args.workers == 1:
        load_domains()
        reports = [verify.unearned(spec, seeds) for spec in specs]
    else:
        with ProcessPoolExecutor(args.workers, initializer=verify._worker_init) as pool:
            reports = list(pool.map(verify.unearned, specs, [seeds] * len(specs)))
    for report in reports:
        for row in report["passes"]:
            print("PASSES {}  seed {}  {}".format(report["catalog_id"], row["seed"], row["plan"]))
        for key in ("not_run", "not_built", "errors"):
            for row in report[key]:
                print("{} {}  seed {}  {}{}".format(key.upper(), report["catalog_id"], row["seed"],
                                                    row["plan"] + ": " if "plan" in row else "", row["error"]))
    if args.json:
        Path(args.json).write_text(json.dumps({"seeds": seeds, "specs": reports}, indent=1), encoding="utf-8")
    passes, not_run, not_built, errors = (sum(len(r[key]) for r in reports)
                                          for key in ("passes", "not_run", "not_built", "errors"))
    print("{} legacy specs on seeds {}: {} plans pass that must not, {} errors; no evidence: {} plans that could not "
          "make their mistake, {} scenes that could not be built".format(
              len(specs), " ".join(map(str, seeds)), passes, errors, not_run, not_built))
    return 1 if passes or errors else 0


def cmd_verify(args):
    log_path = Path(args.log) if args.log else ROOT / DEFAULT_LOG
    entries = read_log(log_path)
    problems = verify_chain(entries)
    print("check log {}: {} entr{}; chain {}".format(rel(log_path), len(entries), "y" if len(entries) == 1 else "ies",
                                                   "intact" if not problems else "BROKEN"))
    for p in problems:
        print("  " + p)
    changed = []
    for entry in entries:
        for f in entry.get("files") or []:
            path = ROOT / f["path"]
            now = file_sha(path) if path.is_file() else None
            if now != f.get("sha256"):
                changed.append((entry.get("seq"), f["path"]))
    for seq, path in changed[-20:]:
        print("  note: {} changed since entry {} checked it".format(path, seq))
    bad = bool(problems)
    if args.rerun:
        sys.path.insert(0, str(ROOT))
        from house_sim.kernel.plugins import load_domains
        load_domains()
        current = code_fingerprints()
        for entry in [e for e in entries if "_unreadable" not in e][-args.rerun:]:
            stale = [f["path"] for f in entry.get("files") or []
                     if not (ROOT / f["path"]).is_file() or file_sha(ROOT / f["path"]) != f.get("sha256")]
            if stale or (entry.get("code") or {}).get("code_fingerprint") != current.get("code_fingerprint"):
                print("  rerun seq {}: skipped ({})".format(entry.get("seq"), "files changed: " + ", ".join(stale)
                                                             if stale else "the code changed since"))
                continue
            opts = entry.get("options") or {}
            # the entry's own options: a schema-4 entry at its level (its seeds only when the entry forced them)
            seeds = opts.get("seeds") if not opts.get("level") or opts.get("schema4_seeds_forced") else None
            _, results, _ = check([ROOT / f["path"] for f in entry["files"]], seeds, args.workers,
                                  opts.get("perception"), opts.get("camera"), opts.get("gen"), opts.get("ids"),
                                  opts.get("level"), parse_shard(opts["shard"]) if opts.get("shard") else None)

            def line(r):
                return (r.get("verdict"), r.get("hardening"), r.get("level_passes"))
            now = {r["catalog_id"]: line(r) for r in results}
            then = {r["catalog_id"]: line(r) for r in entry.get("results") or []}
            diff = sorted(k for k in set(now) | set(then) if now.get(k) != then.get(k))
            print("  rerun seq {}: {}".format(entry.get("seq"), "verdicts reproduce ({} specs)".format(len(now))
                                              if not diff else "VERDICTS DIFFER: " + ", ".join(diff[:20])))
            bad = bad or bool(diff)
    return 1 if bad else 0


def cmd_show(args):
    log_path = Path(args.log) if args.log else ROOT / DEFAULT_LOG
    entries = read_log(log_path)
    for entry in entries[-args.last:]:
        if "_unreadable" in entry:
            print("(unreadable line)")
            continue
        counts = {}
        for r in entry.get("results") or []:
            if r.get("hardening"):
                counts[r["hardening"]] = counts.get(r["hardening"], 0) + 1
        print("seq {} {} {} {} files {}: {} pass, {} fail{}{} digest {}".format(
            entry.get("seq"), entry.get("date"), entry.get("role") or "-", entry.get("batch") or "-",
            ",".join(f["path"] for f in entry.get("files") or []), len(entry.get("passing") or []),
            len(entry.get("failing") or []), " (level {}: {})".format(
                (entry.get("options") or {}).get("level"), ", ".join(
                    "{} {}".format(n, k) for k, n in sorted(counts.items()))) if counts else "",
            "; claim mismatch" if entry.get("mismatch") and any(entry["mismatch"].values()) else "",
            str(entry.get("digest"))[:12]))
    return 0


def build_parser():
    p = argparse.ArgumentParser(description="Spec checks with a hash-chained check log")
    sub = p.add_subparsers(dest="cmd")
    r = sub.add_parser("run", help="verify spec files now and append the result to the check log")
    r.add_argument("files", nargs="*")
    r.add_argument("--all", action="store_true", help="every tasks/authored/*.json")
    r.add_argument("--ids", nargs="+")
    r.add_argument("--shard", type=parse_shard, metavar="I/N",
                   help="check only every N-th spec from the I-th (CI's sharded sample: shards 1..N check every spec "
                        "once)")
    r.add_argument("--seeds", nargs="+", type=int)
    r.add_argument("--workers", type=int)
    r.add_argument("--level", choices=("quick", "standard", "full"),
                   help="schema-4 specs: the verification level (default standard; quick with --seeds, where only G1 "
                        "and G2 are judged); legacy specs ignore it")
    r.add_argument("--perception", choices=("oracle", "realistic"))
    r.add_argument("--camera", choices=("room", "geometric"))
    r.add_argument("--gen", type=int, choices=(1, 2))
    r.add_argument("--claimed", nargs="*", help="the ids the author claims pass (compared with the result)")
    r.add_argument("--claimed-file", help="JSON list of claimed ids, or an object with verified_passing")
    r.add_argument("--role", help="what this check follows (author, review, fix, ci, ...)")
    r.add_argument("--agent", help="the label of the author whose work is checked")
    r.add_argument("--batch", help="the batch or package label")
    r.add_argument("--log", help="check log (default: {})".format(DEFAULT_LOG))
    r.add_argument("--json", help="also write the full entry to this file")
    r.add_argument("--allowlist", action="store_true",
                   help="a failing spec excused on every failing seed by the committed allowlist ({}) does not fail "
                        "the run (CI)".format(KNOWN_FAILING))
    e = sub.add_parser("extra", help="run idle and the legacy specs' wrong plans on extra public seeds: what passes")
    e.add_argument("files", nargs="*")
    e.add_argument("--all", action="store_true", help="every tasks/authored/*.json")
    e.add_argument("--ids", nargs="+")
    e.add_argument("--shard", type=parse_shard, metavar="I/N", help="only every N-th spec from the I-th")
    e.add_argument("--seeds", nargs="+", type=int, help="public seeds (default: tasks/seeds.py extra_seeds)")
    e.add_argument("--workers", type=int)
    e.add_argument("--json", help="also write the reports to this file")
    v = sub.add_parser("verify", help="check the log's hash chain (and re-run the last N entries)")
    v.add_argument("--log")
    v.add_argument("--rerun", type=int, default=0)
    v.add_argument("--workers", type=int)
    s = sub.add_parser("show", help="print the last entries")
    s.add_argument("--log")
    s.add_argument("--last", type=int, default=20)
    return p


def main(argv):
    args = build_parser().parse_args(argv)
    if args.cmd == "run":
        return cmd_run(args)
    if args.cmd == "extra":
        return cmd_extra(args)
    if args.cmd in ("verify", "show") and args.log and not Path(args.log).is_file():     # without --log: none yet
        print("no check log {}".format(args.log), file=sys.stderr)
        return 2
    if args.cmd == "verify":
        return cmd_verify(args)
    if args.cmd == "show":
        return cmd_show(args)
    build_parser().print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
