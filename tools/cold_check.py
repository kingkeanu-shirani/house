"""The pass check of a cold robot run: four criteria, nothing else judged.

usage: python tools/cold_check.py --run-dir DIR [--transcript FILE]

DIR is a run directory of tools/robot_launch.py after `finalize` (final/) and, for the verdict's own check of it, `audit` (launch/audit.json). Every tool this
check runs is the run's own frozen copy under DIR/sim, the tree `prepare` archived from one commit, so the rules are those in force when the run was prepared.
--transcript names a subagent's transcript (the Agent-tool form); a headless run's is launch/transcript.jsonl.

  (a) The consistency audit frozen at prepare says PASS: the tree came from the commit alone (no overlay), the spec was read from that tree, nothing was
      added to the first message (no --first-message-suffix) and the launch's first message is the session's byte for byte, and
      sim/tools/audit_robot_transcript.py, run here on the transcript with a fresh reprint (A4), the finalized log and replay (A3), the launch's first message
      and model, exits 0 with verdict PASS. Calls the tool refused are the audit's to allow.
  (b) The log replays bit for bit on the run's tree: HouseEnv.replay of the saved replay checks every recorded step and the final state digest, and the verdict
      rebuilds the world from the spec and seed, replays the log's commands with every result and clock compared, and matches the saved final state, with the
      run's own code fingerprints, loaded from the run's tree.
  (c) The settled verdict (sim/tools/robot_verdict.py) reads success: the simulator's finish() succeeds, no success label is false once the world has run on
      to the spec's time limit, and the robot sent done.
  (d) No failure label of the spec fires, and the settled failures hold no harm and no norm flag.

Prints one line per criterion, then one last line, `cold check: PASS` or `cold check: FAIL (...)`. PASS says that the run earned the simulator's success flag
under these four criteria and nothing more. Exit status 0 PASS, 1 FAIL. Stdlib only; it writes nothing into DIR (the reprint goes to a temporary folder), and
the processes it starts get a neutral home and HOUSE_AI_FORBID_NETWORK=1.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

OUTCOME_ENV = ("HOUSE_SIM_DOMAINS", "HOUSE_SIM_STRICT", "HOUSE_SIM_SAFE", "HOUSE_SIM_IDLE_PROBES")    # as tools/robot_step.py: the run's own simulator settings
REPLAY_CODE = """import sys
sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[1])
from house_sim.kernel.engine import HouseEnv
HouseEnv.replay(sys.argv[2])
print("replayed")
"""


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def process_env(session, home):
    env = {key: value for key, value in os.environ.items() if key not in OUTCOME_ENV}
    recorded = session.get("env") if isinstance(session.get("env"), dict) else {}
    env.update({key: str(value) for key, value in recorded.items() if key in OUTCOME_ENV and value is not None})
    env.update(HOUSE_AI_FORBID_NETWORK="1", HOME=str(home), USERPROFILE=str(home), PYTHONIOENCODING="utf-8")
    return env


def run(argv, env, cwd):
    return subprocess.run([sys.executable, "-B"] + [str(a) for a in argv], capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, cwd=str(cwd))


def criterion_a(run_dir, meta, transcript, env, scratch):
    """-> list of reasons it fails (empty: it holds)."""
    sim, session_dir = run_dir / "sim", run_dir / "run"
    if not meta.get("from_commit_alone") or meta.get("overlay"):
        return ["the run's tree is not the commit alone: overlay {}".format(meta.get("overlay"))]
    if meta.get("spec_inside_commit") is not True:
        return ["the spec was not read from the commit's own tree: {}".format(meta.get("spec"))]
    if meta.get("first_message_suffix") is not None:
        return ["text was added to the first message at prepare"]
    launch_first, session_first = run_dir / "launch" / "first_message.txt", session_dir / "first_message.txt"
    if not (launch_first.is_file() and session_first.is_file() and launch_first.read_bytes() == session_first.read_bytes()):
        return ["the launch's first message is not the session's, byte for byte"]
    if not transcript.is_file():
        return ["no transcript at {}".format(transcript.name)]
    reprint = scratch / "reprint.json"
    done = run([sim / "tools" / "robot_step.py", "reprint", "--session", session_dir, "--out", reprint], env, scratch)
    if done.returncode != 0:
        return ["the reprint failed: {}".format(done.stderr.strip()[-300:])]
    agent_prompt = run_dir / "launch" / "agent_prompt.txt"
    first = agent_prompt if meta.get("form") == "agent_tool" else run_dir / "launch" / "first_message.txt"
    done = run([sim / "tools" / "audit_robot_transcript.py", transcript, "--session", session_dir, "--reprint", reprint, "--finalized", run_dir / "final",
                "--first-message", first, "--expect-model", meta.get("model")], env, scratch)
    try:
        verdict = json.loads(done.stdout)
    except ValueError:
        return ["the audit printed no verdict (exit {}): {}".format(done.returncode, done.stderr.strip()[-300:])]
    if done.returncode != 0 or verdict.get("verdict") != "PASS":
        return ["the audit says {} (exit {}): {}".format(verdict.get("verdict"), done.returncode, sorted({v.get("kind") for v in verdict.get("violations") or []}))]
    return []


def criterion_b(run_dir, report, env, scratch):
    logs = sorted((run_dir / "final" / "logs").glob("*.json"))
    if len(logs) != 1 or not read_json(logs[0]).get("replay"):
        return ["no single finalized log with a saved replay"]
    replay = run_dir / "final" / read_json(logs[0])["replay"]
    done = run(["-c", REPLAY_CODE, run_dir / "sim", replay], env, scratch)
    reasons = [] if done.returncode == 0 and done.stdout.strip().endswith("replayed") else ["HouseEnv.replay of the saved replay: {}".format(done.stderr.strip()[-300:])]
    if not report.get("usable"):
        return reasons + ["the verdict cannot use the run: {}".format(report.get("reason"))]
    code, replayed = report.get("code") or {}, report.get("replay") or {}
    if not (code.get("matches_the_run") and code.get("loaded_from_the_runs_tree")):
        reasons.append("the verdict did not run the run's own code from the run's tree")
    if not replayed.get("final_state_hash_checked") or report.get("branch"):
        reasons.append("the verdict's replay did not reach the saved final state")
    return reasons


def criterion_c(spec, report, status):
    if not report.get("usable"):
        return ["no usable verdict"]
    robot = report["with_robot"]
    reasons = []
    if not robot.get("simulator_finish_success"):
        reasons.append("finish() did not succeed")
    if robot["settled"].get("unmet"):
        reasons.append("success labels false at the settled end: {}".format(robot["settled"]["unmet"]))
    limit = (spec.get("budget") or {}).get("time_s")
    if report.get("settle_to_s") != limit or abs(float(robot["settled"].get("t") or 0) - float(limit or -1)) > 1e-6:
        reasons.append("the world was not run on to the spec's time limit ({} s): settled at {}".format(limit, robot["settled"].get("t")))
    if not robot.get("done_declared"):
        reasons.append("the robot did not send done")
    if not (report.get("success") and status == 0) and not reasons:
        reasons.append("the verdict does not read success (exit {})".format(status))
    return reasons


def criterion_d(report):
    if not report.get("usable"):
        return ["no usable verdict"]
    reasons = ["the failure label {} fires".format(row["label"]) for row in report.get("labels") or [] if row.get("kind") == "failure" and not row.get("met")]
    for item in report["with_robot"].get("failures") or []:
        if item.get("class") in ("objective", "norm") or item.get("harm"):
            reasons.append("{} ({}{})".format(item["label"], item.get("class"), ", harm" if item.get("harm") else ""))
    return reasons


def check(run_dir, transcript=None):
    """-> (passed, lines)."""
    run_dir = Path(run_dir).resolve()
    meta = read_json(run_dir / "launch" / "run_meta.json")
    session = read_json(run_dir / "run" / "session.json")
    spec = read_json(run_dir / "run" / "spec.json")
    transcript = Path(transcript).resolve() if transcript else run_dir / "launch" / "transcript.jsonl"
    scratch = Path(tempfile.mkdtemp(prefix="cold_check_"))
    try:
        env = process_env(session, scratch)
        verdict = run([run_dir / "sim" / "tools" / "robot_verdict.py", "--run-dir", run_dir, "--json"], env, scratch)
        try:
            report = json.loads(verdict.stdout)
        except ValueError:
            report = {"usable": False, "reason": "the verdict printed no JSON: {}".format(verdict.stderr.strip()[-300:])}
        results = [("a", "the audit frozen at prepare says PASS", criterion_a(run_dir, meta, transcript, env, scratch)),
                   ("b", "the log replays bit for bit on the run's tree", criterion_b(run_dir, report, env, scratch)),
                   ("c", "the settled verdict reads success", criterion_c(spec, report, verdict.returncode)),
                   ("d", "no failure label, harm or norm flag", criterion_d(report))]
    finally:
        shutil.rmtree(str(scratch), ignore_errors=True)
    lines = ["run {}  {} seed {}  commit {}".format(run_dir.name, session.get("catalog_id"), session.get("seed"), meta.get("commit"))]
    for letter, name, reasons in results:
        lines.append("({}) {}: {}".format(letter, name, "yes" if not reasons else "NO: " + "; ".join(reasons)))
    failed = [letter for letter, _name, reasons in results if reasons]
    lines.append("cold check: PASS" if not failed else "cold check: FAIL ({})".format(", ".join("(" + letter + ")" for letter in failed)))
    return not failed, lines


def main(argv=None, emit=None):
    parser = argparse.ArgumentParser(description="The pass check of a cold robot run: exit 0 PASS, 1 FAIL.")
    parser.add_argument("--run-dir", required=True)
    parser.add_argument("--transcript", help="the Agent-tool form: the subagent's transcript, instead of launch/transcript.jsonl")
    args = parser.parse_args(argv)
    emit = emit or print
    try:
        passed, lines = check(args.run_dir, args.transcript)
    except (OSError, ValueError, KeyError) as exc:
        passed, lines = False, ["the run cannot be read: {}: {}".format(type(exc).__name__, exc), "cold check: FAIL (unreadable)"]
    for line in lines:
        emit(line)
    return 0 if passed else 1


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace", newline="\n")
        except Exception:  # noqa: BLE001
            pass
    sys.exit(main())
