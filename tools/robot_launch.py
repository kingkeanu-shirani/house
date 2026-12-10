"""Start, audit and finalize a run of the robot driven by a headless `claude -p --safe-mode` child, the primary form (docs/EVAL_HARNESS.md,
"Driving the robot through one shell command"). Stdlib only. Commands, all from the checkout:

    python tools/robot_launch.py prepare --commit REV --spec FILE [--catalog-id ID] --seed N [--nonce TEXT] [--root DIR] [--name sim_x] [--agent-tool-form]
    python tools/robot_launch.py launch --run-dir DIR [--dry] [--stall-s 900] [--max-wall-s 14400]
    python tools/robot_launch.py resume --run-dir DIR --cause TEXT [--dry] [--stall-s 900] [--max-wall-s 14400]
    python tools/robot_launch.py audit --run-dir DIR [--transcript FILE (the Agent-tool form only)] [--finalized OUT]
    python tools/robot_launch.py finalize --run-dir DIR --out OUT [--agent-label TEXT] [--stop-reason TEXT]

`prepare` makes a neutral run directory: a frozen `git archive` of the named commit in sim/, the session in run/, and work/ with
only a few-line robot.py, the child's working directory. So the robot sees `python robot.py step ...`, no spec path, no project word,
and edits in the checkout cannot move the code under a run. `--spec` is read from the frozen tree when the relative path names a file inside it
(run_meta.json: spec_inside_commit, spec_in_commit); one that climbs out of it through "..", or names no file there, is recorded as outside. `launch` starts the child there and waits;
`--dry` prints the exact command, the environment's names and what would be checked, and starts nothing. Both forms refuse at prepare when
what the robot reads names the home folder, the user, the run directory, the spec path, the catalog id, the nonce or one of the audit's project
words (tools/audit_robot_transcript.py PROJECT_WORDS).

The Agent-tool form (`prepare --agent-tool-form`), the fallback when the headless login cannot be used. No child: the parent gives a subagent the few
lines prepare wrote to launch/agent_prompt.txt, and nothing else. A subagent's shell starts in its parent's folder and goes back there after every call, so it cannot
stand in work/. Its shell can reach robot.py through ~/ as one simple command, `python ~/robot_run/sim_x/work/robot.py step ...`, which names neither the user nor the
tree. That line and the briefing, whose short form is the same on every attempt, are all it gets; the run directory must be under the home folder. prepare runs the
form through Git Bash from another working directory and refuses if the words do not reach the page, or if the texts name the home folder, the user, the run directory or the spec.

The child's environment is built from CHILD_ENV, a list of names, plus FIXED_ENV. Nothing else from this process reaches it, so
ANTHROPIC_API_KEY, ANTHROPIC_AUTH_TOKEN, ANTHROPIC_BASE_URL and CLAUDE_CODE_USE_* are left out by not being named, and their
values are never read or printed. Two more gates stop an API bill: before starting, `claude auth status` under that environment
must report a login that is not a key; and the child's first record must say apiKeySource "none", or it is killed at once.
`--bare` is never used: its auth is an API key only.

When the child ends without the episode being over, launch writes why in child_exit.json and `finalize` passes it on: the robot
idles from its last command to the end of the episode and the run stays published (tools/robot_step.py).

A run cut by a restart is resumed, never replaced: `resume` starts the same child with the same flags and environment, `--resume ID` in place of
`--session-id ID`, and the single message "Continue." on stdin. Only a cut qualifies: the launcher itself never saw its child end (no
child_exit.json) and that child no longer runs (launch/child_pid.json, written as each child starts: its process id and start time), or the child
ended with no result record; the episode is not over; and no stream of the run holds a result record (a turn that ended is finalized, never resumed).
The one exception is a run cut by a usage limit, the 5-hour or the weekly one (the owner's ruling of 2026-12-09): a result record that is Claude Code's
own usage-limit error, word for word (USAGE_LIMIT_TEXT) with the fields its stream gives it, and the last record of its stream. That run is resumed the
same way once the limit's reset time has passed, never replaced. A child that ended its turn otherwise, stalled, hit another limit or erred is not
resumed. Each resume is a row of launch/resumes.jsonl (the cause the operator gives, the kind of cut, for a usage limit Claude Code's words, the limit and
its reset time, when the cut came and the gap until the resume, and the stored command count), its stream is
launch/child_stream_resume_K.jsonl, the earlier child_exit.json is kept as child_exit_before_resume_K.json, and the transcript is copied again
after the resume. The audit counts each "Continue." and voids on any other message after the first.
"""
import argparse
import glob
import hashlib
import importlib.util
import io
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tarfile
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORK = "work"                           # the child's working directory
MODEL = "claude-opus-5-5"               # frozen for the runs (default effort, so no --effort)
ALLOWED_TOOLS = "Bash(python robot.py *)"
CONTINUE_TEXT = "Continue."             # the single message a cut run (a restart or a usage limit) is resumed with
# A usage-limit cut, the only finished turn that is resumed. Claude Code 2.1.332's own words for a refused 5-hour or weekly limit (its rate-limit
# message builder, read from the installed bundle): the limit's name, or the plain "limit" when usage credits were refused as well, its reset time as it
# formats it, then its optional suffixes. Its stream marks that turn api_error "usage_limit_reached", status 429, and names the limit in rate_limit_info.
USAGE_LIMITS = {"five_hour": "5-hour limit", "seven_day": "weekly limit"}
_RESETS = r"(?: \u00b7 resets (?:[A-Z][a-z]{2} \d{1,2}, (?:\d{4}, )?)?\d{1,2}(?::\d{2})?[ap]m \([A-Za-z0-9_+/-]+\))"     # its time, then the IANA time zone
USAGE_LIMIT_TEXT = re.compile(r"You've hit your (?:(?P<name>5-hour limit|weekly limit)" + _RESETS + r"?(?: \u00b7 progress saved)?(?: \u00b7 out of usage credits)?"
                              r"|limit(?:" + _RESETS + r"(?: \u00b7 progress saved)?)?)")
AUTOCOMPACT = "auto"                    # frozen: compaction is disclosed by audit check A7, an overflow would end the run
ARCHIVE_PATHS = ("house_sim", "tools", "tasks")     # what a run needs of the commit; the fingerprints cover house_sim
DEFAULT_ROOT = Path.home() / "robot_run"
STALL_S = 900.0                         # no record from the child for this long
MAX_WALL_S = 14400.0
FORBIDDEN_NAMES = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
FORBIDDEN_PREFIXES = ("CLAUDE_CODE_USE_",)
CHILD_ENV = ("PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "OS", "USERPROFILE", "USERNAME", "USERDOMAIN", "COMPUTERNAME", "HOME", "HOMEDRIVE",
             "HOMEPATH", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432", "COMMONPROGRAMFILES", "COMMONPROGRAMFILES(X86)",
             "COMMONPROGRAMW6432", "TEMP", "TMP", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "LANG", "LC_ALL", "TZ",
             "CLAUDE_CODE_GIT_BASH_PATH",       # where Git Bash is, when it had to be said
             "CLAUDE_CODE_OAUTH_TOKEN")         # `claude setup-token`: the subscription's own long-lived login, when the owner made one
FIXED_ENV = {"HOUSE_AI_FORBID_NETWORK": "1", "MSYS_NO_PATHCONV": "1", "MSYS2_ARG_CONV_EXCL": "*",
             "BASH_MAX_OUTPUT_LENGTH": "30000", "BASH_DEFAULT_TIMEOUT_MS": "600000", "BASH_MAX_TIMEOUT_MS": "600000",
             "DISABLE_AUTOUPDATER": "1", "DISABLE_TELEMETRY": "1", "DISABLE_ERROR_REPORTING": "1", "DISABLE_COST_WARNINGS": "1"}
CHILD_SETTINGS = json.dumps({"attribution": {"commit": "", "pr": ""}}, separators=(",", ":"))   # no git-attribution reminder in the priming
# The child's working directory holds only this. Claude Code lets read-only shell commands through without asking inside the working directory (tested: `cat`
# and `; cat` ran under this very allow-list), so the session and the tree sit beside it, where asking means refused. Only the robot's verbs get through.
ROBOT_PY = '''"""The robot's one command."""
import os, runpy, sys
top = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
tool = os.path.join(top, "sim", "tools", "robot_step.py")
verb = sys.argv[1:2] if sys.argv[1:2] in (["step"], ["more"], ["brief"]) else ["step", "--refused"]
sys.argv = [tool] + verb + sys.argv[2:] + ["--session", os.path.join(top, "run")]
runpy.run_path(tool, run_name="__main__")
'''


class LaunchError(Exception):
    """A problem the operator reads on stderr."""


def _now():
    return datetime.now(timezone.utc).isoformat()


def _write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=1), encoding="utf-8")


def child_env(source=None):
    """The child's whole environment: named variables from `source`, then the fixed ones. No other name can get in. This Python's
    own folder goes first on PATH: through the Windows Store alias every `python robot.py` costs seconds more to start."""
    source = os.environ if source is None else source
    env = {name: source[name] for name in CHILD_ENV if name in source}
    env.update(FIXED_ENV)
    env["PATH"] = str(Path(sys.executable).resolve().parent) + os.pathsep + env.get("PATH", "")
    for name in env:
        if name in FORBIDDEN_NAMES or name.startswith(FORBIDDEN_PREFIXES):
            raise LaunchError("the child's environment names {}".format(name))
    return env


def child_command(run_dir, meta, executable="claude", resume=False):
    """The exact command. The briefing is a file and the first message is stdin: 96,000 characters do not fit a Windows command line.
    resume: the same command continuing the same session (no --fork-session, so the id and the transcript file stay the same)."""
    return [executable, "-p", "--safe-mode", "--model", meta["model"], "--system-prompt-file", str(Path(run_dir) / "run" / "briefing.txt"), "--tools", "Bash",
            "--allowedTools", ALLOWED_TOOLS, "--permission-prompts", "none", "--strict-mcp-config", "--disable-slash-commands", "--settings", CHILD_SETTINGS,
            "--resume" if resume else "--session-id", meta["session_id"], "--autocompact", AUTOCOMPACT, "--output-format", "stream-json", "--verbose"]


def _git(*args, capture=True):
    done = subprocess.run(["git", "-C", str(ROOT)] + list(args), capture_output=capture)
    if done.returncode != 0:
        raise LaunchError("git {} failed: {}".format(args[0], done.stderr.decode("utf-8", "replace")[:300]))
    return done.stdout


def freeze_tree(commit, target, overlay=()):
    """`git archive` of the commit into target, then any overlay files from the working tree (a throwaway check only: a run
    named in public comes from a commit alone). -> (full commit id, overlay records)."""
    full = _git("rev-parse", "--verify", commit + "^{commit}").decode("ascii").strip()
    data = _git("archive", "--format=tar", full, *ARCHIVE_PATHS)
    target.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        tar.extractall(str(target))
    applied = []
    for rel in overlay:
        source = ROOT / rel
        (target / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(str(source), str(target / rel))
        applied.append({"path": rel, "sha256": hashlib.sha256(source.read_bytes()).hexdigest()})
    return full, applied


def run_tool(run_dir, *args):
    """tools/robot_step.py in the frozen tree, under its own process. -> CompletedProcess."""
    env = dict(child_env(), PYTHONIOENCODING="utf-8")
    return subprocess.run([sys.executable, str(Path(run_dir) / "sim" / "tools" / "robot_step.py")] + list(args), capture_output=True, text=True, encoding="utf-8", env=env, cwd=str(run_dir))


def linked(path):
    """A symlink, or on Windows a junction or any other reparse point: the name the robot would read is not the folder's."""
    try:
        found = os.lstat(str(path))
    except OSError:
        return False
    return stat.S_ISLNK(found.st_mode) or bool(getattr(found, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def agent_tool_reach(run_dir):
    """How a subagent's shell reaches robot.py from any working directory, naming neither the user nor the tree."""
    try:
        relative = run_dir.relative_to(Path.home())         # both as written: the run directory is never resolved
    except ValueError:
        raise LaunchError("the Agent-tool form reaches robot.py through ~/: the run directory must be under the home folder ({} is not)".format(run_dir))
    reach = "~/" + (relative / WORK / "robot.py").as_posix()
    if not re.fullmatch(r"[A-Za-z0-9_./~-]+", reach):
        raise LaunchError("the Agent-tool form's path must be one plain shell word: {}".format(reach))
    return reach


def git_bash():
    """The Git Bash a Bash tool would use on this machine, or None."""
    names = [os.environ.get("CLAUDE_CODE_GIT_BASH_PATH"), r"C:\Program Files\Git\bin\bash.exe", r"C:\Program Files (x86)\Git\bin\bash.exe"] if os.name == "nt" else [shutil.which("bash")]
    for name in names:
        if name and Path(name).is_file():
            return name
    return shutil.which("bash") if os.name == "nt" and "git" in str(shutil.which("bash")).lower() else None


def check_reach(run_dir, reach):
    """The form, as the robot will type it, through a real shell in another working directory. -> "ok" or why it was not run."""
    bash = git_bash()
    if bash is None:
        return "not run: no Git Bash here"
    done = subprocess.run([bash, "-c", "python {} brief --part 1".format(reach)], capture_output=True, text=True, encoding="utf-8", cwd=str(run_dir.parent))
    pages = json.loads((run_dir / "run" / "briefing_pages.json").read_text(encoding="utf-8"))
    if done.returncode != 0 or done.stdout.strip() != pages[0].strip():
        raise LaunchError("the Agent-tool form does not reach robot.py from another folder: status {}: {}".format(done.returncode, (done.stderr or done.stdout)[:300]))
    return "ok"


def project_words():
    """The audit's own list of words that void a run when they reach the robot (one list, read from the tree beside this file)."""
    spec = importlib.util.spec_from_file_location("robot_launch_audit", str(Path(__file__).resolve().parent / "audit_robot_transcript.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.PROJECT_WORDS


def revealing_in(run_dir, spec_path, session):
    """What the robot reads must name nothing of who or where, and no project word. -> [(file, what)] found."""
    home = Path.home().resolve()
    words = {"the home folder": [str(home), home.as_posix()], "the run directory": [str(run_dir), run_dir.as_posix()], "the spec path": [str(spec_path), Path(spec_path).as_posix()],
             "the catalog id": [session["catalog_id"]], "the nonce": [session["episode_nonce"]]}
    patterns = {what: re.compile("|".join(re.escape(word) for word in texts), re.IGNORECASE) for what, texts in words.items()}
    user = os.environ.get("USERNAME") or os.environ.get("USER")
    if user and len(user) >= 3:
        patterns["the user name"] = re.compile(r"\b{}\b".format(re.escape(user)), re.IGNORECASE)
    found = []
    for word in project_words():
        patterns["a project word ({})".format(word)] = re.compile(re.escape(word), re.IGNORECASE)
    for path in (run_dir / "launch" / "agent_prompt.txt", run_dir / "launch" / "first_message.txt", run_dir / "run" / "briefing.txt", run_dir / "run" / "briefing_pages.json",
                 run_dir / "run" / "first_message.txt"):
        if not path.is_file():
            continue                        # agent_prompt.txt: the Agent-tool form only
        text = path.read_text(encoding="utf-8")
        found.extend((path.name, what) for what, pattern in patterns.items() if pattern.search(text))
    return found


def cmd_prepare(args):
    name = args.name or "sim_" + secrets.token_hex(3)
    root = (Path(args.root) if args.root else DEFAULT_ROOT).absolute()
    run_dir = root / name                   # as written, never resolved: the robot reads this path in its working directory
    if linked(root):
        raise LaunchError("the run root is a symlink or junction: the robot would read another folder's name: {}".format(root))
    if run_dir.exists():
        raise LaunchError("the run directory exists already: a run is never restarted in place: {}".format(run_dir))
    reach = agent_tool_reach(run_dir) if args.agent_tool_form else None
    run_dir.mkdir(parents=True)
    sim = run_dir / "sim"
    commit, overlay = freeze_tree(args.commit, sim, args.overlay or ())
    spec = Path(args.spec)
    in_tree = (sim / spec).resolve() if not spec.is_absolute() else None
    spec_path = in_tree if in_tree is not None and in_tree.is_file() else spec.resolve()
    inside = spec_path == in_tree and in_tree.is_relative_to(sim.resolve())         # a path through ".." is not inside
    (run_dir / WORK).mkdir()
    (run_dir / WORK / "robot.py").write_bytes(ROBOT_PY.encode("utf-8"))       # these bytes exactly: the pass check compares them with the commit's
    start = ["start", "--session", str(run_dir / "run"), "--spec", str(spec_path), "--seed", str(args.seed), "--robot-script", "robot.py"]
    if reach:
        start += ["--reach", reach]                 # a subagent has another working directory
    if args.catalog_id:
        start += ["--catalog-id", args.catalog_id]
    if args.nonce:
        start += ["--nonce", args.nonce]
    done = run_tool(run_dir, *start)
    if done.returncode != 0:
        raise LaunchError("the session did not start: {}".format(done.stderr[-1000:]))
    launch = run_dir / "launch"
    launch.mkdir()
    message = (run_dir / "run" / "first_message.txt").read_text(encoding="utf-8")
    if args.first_message_suffix:
        message = message.rstrip("\n") + "\n\n" + args.first_message_suffix + "\n"
    with open(launch / "first_message.txt", "w", encoding="utf-8", newline="\n") as handle:
        handle.write(message)
    form = "agent_tool" if reach else "headless"
    meta = {"format": "house-robot-launch-v1", "form": form, "commit": commit, "overlay": overlay, "from_commit_alone": not overlay, "spec": str(spec_path), "spec_inside_commit": inside,
            "spec_in_commit": in_tree.relative_to(sim.resolve()).as_posix() if inside else None,
            "seed": args.seed, "model": MODEL, "session_id": str(uuid.uuid4()), "autocompact": AUTOCOMPACT, "first_message_suffix": args.first_message_suffix, "created_utc": _now()}
    _write_json(launch / "run_meta.json", meta)
    out = {"run_dir": run_dir.as_posix(), "form": form, "commit": commit, "from_commit_alone": not overlay, "session_id": meta["session_id"]}
    if not reach:
        found = revealing_in(run_dir, spec_path, json.loads((run_dir / "run" / "session.json").read_text(encoding="utf-8")))
        if found:
            raise LaunchError("what the robot reads names something it must not: {}".format(found))
    if reach:
        said = run_tool(run_dir, "launch", "--session", str(run_dir / "run"))
        if said.returncode != 0:
            raise LaunchError("the prompt could not be written: {}".format(said.stderr[-1000:]))
        with open(launch / "agent_prompt.txt", "w", encoding="utf-8", newline="\n") as handle:
            handle.write(said.stdout.rstrip("\n") + "\n")
        session = json.loads((run_dir / "run" / "session.json").read_text(encoding="utf-8"))
        found = revealing_in(run_dir, spec_path, session)
        if found:
            raise LaunchError("what the robot reads names something it must not: {}".format(found))
        out.update(agent_prompt=(launch / "agent_prompt.txt").as_posix(), typed_form="python " + reach, reach_check=check_reach(run_dir, reach), prompt_sha256=session["prompt_sha256"])
    return out


def _load_meta(run_dir):
    path = Path(run_dir) / "launch" / "run_meta.json"
    if not path.is_file():
        raise LaunchError("not a prepared run directory: {}".format(run_dir))
    return json.loads(path.read_text(encoding="utf-8"))


def auth_gate(executable, env):
    """-> the non-identifying fields of `claude auth status` under the child's environment. Raises unless it is a login and not a key."""
    done = subprocess.run([executable, "auth", "status"], env=env, capture_output=True, text=True, encoding="utf-8", timeout=120)
    try:
        status = json.loads(done.stdout)
    except ValueError:
        raise LaunchError("`claude auth status` printed no JSON; nothing was started")
    kept = {key: status.get(key) for key in ("loggedIn", "authMethod", "apiProvider", "subscriptionType", "apiKeySource") if key in status}
    method = str(kept.get("authMethod", "")).lower()
    if not kept.get("loggedIn"):
        raise LaunchError("Claude Code is not logged in under the child's environment ({}). The owner runs `claude auth login` once in a terminal, on the subscription; nothing was started".format(kept))
    if kept.get("apiKeySource") or "key" in method or "api" in method:
        raise LaunchError("Claude Code would use an API key ({}); nothing was started".format(kept))
    if kept.get("apiProvider") not in (None, "firstParty"):
        raise LaunchError("Claude Code would use another provider ({}); nothing was started".format(kept))
    return kept


def process_started(pid):
    """-> a mark of the running process pid (on Windows its creation time; elsewhere 0), None when no such process runs, -1 when it runs and cannot be read."""
    if os.name != "nt":
        try:
            os.kill(int(pid), 0)
        except ProcessLookupError:
            return None
        except PermissionError:
            return -1
        return 0
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.OpenProcess(0x1000, False, int(pid))         # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return -1 if ctypes.get_last_error() == 5 else None      # access denied: it runs
    try:
        code, times = wintypes.DWORD(), [wintypes.FILETIME() for _ in range(4)]
        if not kernel.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value != 259:      # STILL_ACTIVE
            return None
        if not kernel.GetProcessTimes(handle, *[ctypes.byref(t) for t in times]):
            return -1
        return (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
    finally:
        kernel.CloseHandle(handle)


def _kill_tree(process):
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True)
    else:
        process.kill()


def stop_reason_of(exit_info, episode_over):
    """Why the robot stopped driving, in one word, from what the child did. None when the episode ended properly."""
    if episode_over:
        return None
    if exit_info.get("killed"):
        return exit_info["killed"]
    result = exit_info.get("result") or {}
    if not result:
        return "child_ended_without_a_result"
    if not result.get("is_error"):
        return "turn_ended_without_done"
    words = " ".join(str(result.get(key, "")) for key in ("subtype", "result", "api_error_status")).lower()
    if "limit" in words or "429" in words or "overloaded" in words:
        return "usage_limit"
    return "child_error"


def _episode_over(run_dir):
    path = Path(run_dir) / "run" / "steps.jsonl"
    if not path.is_file():
        return False
    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return bool(lines and json.loads(lines[-1]).get("over"))


def transcript_path(session_id):
    """Where Claude Code wrote the transcript: <config>/projects/<encoded cwd>/<session id>.jsonl, found by the id."""
    found = glob.glob(str(Path.home() / ".claude" / "projects" / "*" / (session_id + ".jsonl")))
    return Path(found[0]) if found else None


def watch_child(process, stream_path, stall_s, max_wall_s, gate=None):
    """Copy the child's records to stream_path until it ends. -> (records, killed reason or None)."""
    state = {"last": time.monotonic(), "killed": None}
    started = state["last"]

    def watchdog():
        while process.poll() is None:
            now = time.monotonic()
            reason = "child_stalled" if now - state["last"] > stall_s else ("wall_limit" if now - started > max_wall_s else None)
            if reason:
                state["killed"] = reason
                _kill_tree(process)
                return
            time.sleep(1.0)

    threading.Thread(target=watchdog, daemon=True).start()
    records = []
    with open(stream_path, "w", encoding="utf-8", newline="\n") as out:
        for line in process.stdout:
            state["last"] = time.monotonic()
            out.write(line)
            out.flush()
            try:
                record = json.loads(line)
            except ValueError:
                continue
            records.append(record)
            if gate is not None and record.get("type") == "system" and record.get("subtype") == "init":
                problem = gate(record)
                if problem:
                    state["killed"] = problem
                    _kill_tree(process)
    process.wait()
    process.stdout.close()
    return records, state["killed"]


def init_gate(record):
    """The child's first record says which credential it will use. Anything but none stops it before its first request."""
    if record.get("apiKeySource") not in (None, "none"):
        return "would_use_an_api_key"
    return None


def _launched(run_dir):
    return (run_dir / "launch" / "child_stream.jsonl").exists() or (run_dir / "launch" / "child_exit.json").exists()


def _resumes(run_dir):
    path = run_dir / "launch" / "resumes.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()] if path.is_file() else []


def cmd_launch(args, resume=False):
    run_dir = Path(args.run_dir).resolve()
    meta = _load_meta(run_dir)
    if meta.get("form") == "agent_tool":
        raise LaunchError("this run directory was prepared for the Agent-tool form: give a subagent launch/agent_prompt.txt; a child would be held to the wrong form")
    env = child_env()
    executable = shutil.which("claude", path=env.get("PATH")) or "claude"
    command = child_command(run_dir, meta, executable, resume=resume)
    message = run_dir / "launch" / ("continue.txt" if resume else "first_message.txt")
    previous = None
    if resume:
        previous = _resume_gate(run_dir)
    elif _launched(run_dir) and not args.dry:
        raise LaunchError("this run directory has been launched already: no retries (a run cut by a restart or a usage limit is resumed: `resume`)")
    if args.dry:
        return {"dry": True, "resume": resume, "cwd": (run_dir / WORK).as_posix(), "command": subprocess.list2cmdline(command) + ' < "{}"'.format(message), "argv": command,
                "stdin": CONTINUE_TEXT if resume else message.name, "env_names": sorted(env), "env_fixed": FIXED_ENV, "commit": meta["commit"], "from_commit_alone": meta["from_commit_alone"],
                "gates": ["claude auth status under this environment: a login that is not a key", 'first record: apiKeySource "none"'],
                "stall_s": args.stall_s, "max_wall_s": args.max_wall_s, "transcript": "<config>/projects/<encoded cwd>/{}.jsonl, copied to launch/transcript.jsonl".format(meta["session_id"])}
    auth = auth_gate(executable, env)
    suffix = ""
    if resume:
        number = len(_resumes(run_dir)) + 1
        suffix = "_resume_{}".format(number)
        with open(message, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(CONTINUE_TEXT + "\n")
        if (run_dir / "launch" / "child_exit.json").exists():
            os.replace(str(run_dir / "launch" / "child_exit.json"), str(run_dir / "launch" / "child_exit_before{}.json".format(suffix)))
        row = dict({"resume": number, "utc": _now(), "cause": args.cause, "at_command": _stored_commands(run_dir)}, **previous, auth=auth)
        with open(run_dir / "launch" / "resumes.jsonl", "a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    else:
        meta["auth"] = auth
        _write_json(run_dir / "launch" / "run_meta.json", meta)
    started = time.monotonic()
    with open(message, "rb") as stdin, open(run_dir / "launch" / "child_stderr{}.txt".format(suffix), "wb") as stderr:
        process = subprocess.Popen(command, stdin=stdin, stdout=subprocess.PIPE, stderr=stderr, env=env, cwd=str(run_dir / WORK), text=True, encoding="utf-8", errors="replace")
        _write_json(run_dir / "launch" / "child_pid.json", {"pid": process.pid, "started": process_started(process.pid), "resume": len(_resumes(run_dir)), "utc": _now()})
        records, killed = watch_child(process, run_dir / "launch" / "child_stream{}.jsonl".format(suffix), args.stall_s, args.max_wall_s, gate=init_gate)
    result = next((r for r in reversed(records) if r.get("type") == "result"), None)
    kept = {key: result.get(key) for key in ("subtype", "is_error", "num_turns", "duration_ms", "duration_api_ms", "api_error_status", "usage", "modelUsage", "result") if key in result} if result else None
    info = {"exit_code": process.returncode, "wall_s": round(time.monotonic() - started, 1), "killed": killed, "result": kept, "utc": _now(), "resumes": len(_resumes(run_dir))}
    over = _episode_over(run_dir)
    info.update(episode_over=over, stop_reason=stop_reason_of(info, over))
    session_id = next((r.get("session_id") for r in records if r.get("type") == "system" and r.get("subtype") == "init" and r.get("session_id")), meta["session_id"])
    found = transcript_path(session_id)
    if found is not None:
        shutil.copyfile(str(found), str(run_dir / "launch" / "transcript.jsonl"))
    info.update(transcript_found=found is not None, session_id=session_id)
    _write_json(run_dir / "launch" / "child_exit.json", info)
    return info


def _stored_commands(run_dir):
    path = Path(run_dir) / "run" / "steps.jsonl"
    return sum(1 for line in path.read_text(encoding="utf-8").splitlines() if line.strip()) if path.is_file() else 0


def _records(stream):
    records = []
    for line in stream.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            records.append(record)
    return records


def usage_limit_cut(records):
    """-> None when no turn of these stream records ended; the cut's facts when they end with Claude Code's own error for a 5-hour or weekly usage
    limit, exactly as its stream gives it (the result the last record, and the error the last assistant record before it). Raises on any other result."""
    results = [record for record in records if record.get("type") == "result"]
    if not results:
        return None
    result = results[-1]
    error = next((record for record in reversed(records) if record.get("type") == "assistant"), {})
    info = (error.get("api_error_params") or {}).get("rate_limit_info") or {}
    text = result.get("result")
    words = USAGE_LIMIT_TEXT.fullmatch(text) if isinstance(text, str) else None
    said = [block.get("text") for block in (error.get("message") or {}).get("content") or [] if isinstance(block, dict)]
    if not (len(results) == 1 and records[-1] is result and words and said == [text] and info.get("status") == "rejected"
            and info.get("rateLimitType") in USAGE_LIMITS and words.group("name") in (None, USAGE_LIMITS.get(info.get("rateLimitType")))
            and (result.get("subtype"), result.get("is_error"), result.get("api_error"), result.get("api_error_status")) == ("success", True, "usage_limit_reached", 429)
            and (error.get("error"), error.get("is_api_error_message"), error.get("api_error")) == ("rate_limit", True, "usage_limit_reached")):
        raise LaunchError("a result record that is not Claude Code's own 5-hour or weekly usage-limit error ({!r}): the turn ended, and a finished turn is "
                          "finalized, never resumed".format(str(text)[:200]))
    return {"limit": info["rateLimitType"], "limit_text": text, "resets_at": info.get("resetsAt")}


def _resume_gate(run_dir):
    """Only a cut run is resumed: launched, not over, and either cut by a restart (no turn of it ended, and the child either never seen to end and
    no longer running, or ended with no result) or cut by a 5-hour or weekly usage limit (usage_limit_cut) whose reset time has passed.
    -> the cut's facts: the earlier stop, the kind of cut, when it came (the last time stamp the child wrote, else its exit file's), the gap from
    then to now and, for a usage limit, Claude Code's words, the limit and its reset time."""
    if not _launched(run_dir):
        raise LaunchError("this run directory was never launched: nothing to resume")
    if _episode_over(run_dir):
        raise LaunchError("the episode is over: nothing to resume")
    streams = sorted((run_dir / "launch").glob("child_stream*.jsonl"))
    resumes = len(_resumes(run_dir))
    latest = run_dir / "launch" / "child_stream{}.jsonl".format("_resume_{}".format(resumes) if resumes else "")
    cut, stamps = None, []
    for stream in streams:
        records = _records(stream)
        try:
            found = usage_limit_cut(records)
        except LaunchError as exc:
            raise LaunchError("{} holds {}".format(stream.name, exc))
        if stream == latest:
            cut, stamps = found, [record["timestamp"] for record in records if isinstance(record.get("timestamp"), str)]
    facts = {"cut": "usage_limit" if cut else "restart", "previous_stop": None}
    if cut:
        if cut["resets_at"] is None or time.time() < cut["resets_at"]:
            raise LaunchError("usage returns at {} (rate_limit_info resetsAt): a run cut by a usage limit is resumed once it has".format(
                datetime.fromtimestamp(cut["resets_at"], timezone.utc).isoformat() if cut["resets_at"] else "an unknown time"))
        facts.update(cut)
    path = run_dir / "launch" / "child_exit.json"
    if not path.is_file():                  # the launcher itself was cut: its child must be gone too
        child = run_dir / "launch" / "child_pid.json"
        if not child.is_file():
            raise LaunchError("no child_pid.json: whether the child still runs cannot be told, so it is not resumed")
        started = json.loads(child.read_text(encoding="utf-8"))
        now = process_started(started.get("pid"))
        if now is not None and (now == -1 or now == started.get("started")):
            raise LaunchError("the child (process {}) still runs: stop it, or wait for it to end, before a resume".format(started.get("pid")))
        return _gap(facts, stamps[-1] if stamps else None)
    exit_info = json.loads(path.read_text(encoding="utf-8"))
    stop = exit_info.get("stop_reason")
    if stop != ("usage_limit" if cut else "child_ended_without_a_result"):
        raise LaunchError("the child ended for another reason ({}): only a run cut by a restart or by a 5-hour or weekly usage limit is resumed".format(stop))
    facts["previous_stop"] = stop
    return _gap(facts, stamps[-1] if stamps else exit_info.get("utc"))


def _gap(facts, cut_utc):
    """The cut's time and the seconds from it to now, the resume (None when no time stamp says when it came)."""
    at = datetime.fromisoformat(cut_utc.replace("Z", "+00:00")).timestamp() if cut_utc else None
    return dict(facts, cut_utc=cut_utc, gap_s=None if at is None else round(time.time() - at, 1))


def cmd_audit(args):
    """A4's fresh reprint from the frozen tree, then the frozen audit over the child's transcript."""
    run_dir = Path(args.run_dir).absolute()     # as written: the audit holds the working directory to this path's work/
    meta = _load_meta(run_dir)
    if args.transcript and meta.get("form") != "agent_tool":
        raise LaunchError("--transcript is for the Agent-tool form: a headless run is audited on its own launch/transcript.jsonl")
    transcript = Path(args.transcript).resolve() if args.transcript else run_dir / "launch" / "transcript.jsonl"
    if not transcript.is_file():
        raise LaunchError("no transcript in {}".format(transcript))
    reprint = run_dir / "launch" / "reprint.json"
    done = run_tool(run_dir, "reprint", "--session", str(run_dir / "run"), "--out", str(reprint))
    if done.returncode != 0:
        raise LaunchError("the reprint failed: {}".format(done.stderr[-1000:]))
    command = [sys.executable, str(run_dir / "sim" / "tools" / "audit_robot_transcript.py"), str(transcript), "--session", str(run_dir / "run"), "--reprint", str(reprint),
               "--expect-model", meta["model"], "--out", str(run_dir / "launch" / "audit.json")]
    agent_prompt = run_dir / "launch" / "agent_prompt.txt"
    if not args.transcript:
        command += ["--first-message", str(run_dir / "launch" / "first_message.txt")]
    elif agent_prompt.is_file():            # a subagent's first message is the launch text
        command += ["--first-message", str(agent_prompt)]
    if args.finalized:
        command += ["--finalized", str(Path(args.finalized).resolve())]
    audited = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", env=dict(child_env(), PYTHONIOENCODING="utf-8"))
    if audited.returncode == 2 or not audited.stdout.strip():
        raise LaunchError("the audit could not read its inputs: {}".format(audited.stderr[-1000:]))
    return json.loads(audited.stdout), audited.returncode


def cmd_finalize(args):
    run_dir = Path(args.run_dir).resolve()
    meta = _load_meta(run_dir)
    path = run_dir / "launch" / "child_exit.json"
    info = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    label = args.agent_label or "Claude ({}) through Claude Code, {}".format(meta["model"], "Agent tool" if meta.get("form") == "agent_tool" else "headless")
    finalize = ["finalize", "--session", str(run_dir / "run"), "--out", str(Path(args.out).resolve()), "--agent-label", label, "--run-id", "robot_" + run_dir.name]
    stop_reason = args.stop_reason or info.get("stop_reason")   # the Agent-tool form has no child to read it from: the parent says why
    if stop_reason:
        finalize += ["--stop-reason", stop_reason]
    done = run_tool(run_dir, *finalize)
    if done.returncode not in (0, 3) or not done.stdout.strip():
        raise LaunchError("finalize failed: {}".format(done.stderr[-1000:]))
    return json.loads(done.stdout), done.returncode


def _parser():
    parser = argparse.ArgumentParser(prog="robot_launch", description="Prepare, launch, audit and finalize a headless run of the robot.")
    sub = parser.add_subparsers(dest="command", required=True)
    prepare = sub.add_parser("prepare")
    prepare.add_argument("--commit", required=True)
    prepare.add_argument("--spec", required=True)
    prepare.add_argument("--catalog-id")
    prepare.add_argument("--seed", required=True, type=int)
    prepare.add_argument("--nonce")
    prepare.add_argument("--root")
    prepare.add_argument("--name")
    prepare.add_argument("--overlay", nargs="*", help="working-tree files copied over the frozen tree: a throwaway check only")
    prepare.add_argument("--first-message-suffix", help="text after the first message: a throwaway check only")
    prepare.add_argument("--agent-tool-form", action="store_true", help="for a subagent: it types python ~/.../work/robot.py, which works from any folder; prepare writes the lines to give it to launch/agent_prompt.txt")
    launch = sub.add_parser("launch")
    launch.add_argument("--run-dir", required=True)
    launch.add_argument("--dry", action="store_true")
    launch.add_argument("--stall-s", type=float, default=STALL_S)
    launch.add_argument("--max-wall-s", type=float, default=MAX_WALL_S)
    resume = sub.add_parser("resume", help='a run cut by a restart or a 5-hour or weekly usage limit: the same child, --resume ID, stdin "Continue."')
    resume.add_argument("--run-dir", required=True)
    resume.add_argument("--cause", required=True, help="why the run was cut, as published (for example: the app restarted, or the weekly usage limit)")
    resume.add_argument("--dry", action="store_true")
    resume.add_argument("--stall-s", type=float, default=STALL_S)
    resume.add_argument("--max-wall-s", type=float, default=MAX_WALL_S)
    audit = sub.add_parser("audit")
    audit.add_argument("--run-dir", required=True)
    audit.add_argument("--finalized")
    audit.add_argument("--transcript", help="the Agent-tool form: a subagent's transcript, instead of launch/transcript.jsonl")
    finalize = sub.add_parser("finalize")
    finalize.add_argument("--run-dir", required=True)
    finalize.add_argument("--out", required=True)
    finalize.add_argument("--agent-label")
    finalize.add_argument("--stop-reason", help="the Agent-tool form: why the robot stopped before the episode ended")
    return parser


def main(argv=None, emit=None):
    emit = emit or print
    args = _parser().parse_args(argv)
    try:
        if args.command == "prepare":
            emit(json.dumps(cmd_prepare(args), ensure_ascii=False, indent=1))
            return 0
        if args.command in ("launch", "resume"):
            emit(json.dumps(cmd_launch(args, resume=args.command == "resume"), ensure_ascii=False, indent=1))
            return 0
        value, status = cmd_audit(args) if args.command == "audit" else cmd_finalize(args)
        emit(json.dumps(value, ensure_ascii=False, indent=1))
        return status
    except LaunchError as exc:
        print("error: {}".format(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
        except Exception:  # noqa: BLE001
            pass
    sys.exit(main())
