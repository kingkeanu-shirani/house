"""Dispatch evaluation command-line flags to the owning module's main(argv)."""
import importlib
import re
import sys
from pathlib import Path

FLAGS = {
    "--init-split-key": "splits", "--build-test-manifest": "splits", "--verify-commitment": "splits", "--split-info": "splits",
    "--run-agent": "run",
    "--leaderboard": "leaderboard", "--verify-submission": "leaderboard",
    "--export-dataset": "dataset", "--validate-dataset": "dataset",
    "--viewer": "viewer",
}
COMMANDS = ("demo", "bench")            # start.py; only as the first word


def _flag(arg):
    return str(arg).split("=", 1)[0]          # argparse also reads --flag=value


def wants(argv):
    return (argv and argv[0] in COMMANDS) or any(_flag(a) in FLAGS for a in argv)


def main(argv):
    if argv[0] in COMMANDS:
        from . import start
        return start.main(list(argv))
    for arg in argv:
        if _flag(arg) in FLAGS:
            module = importlib.import_module("house_sim.eval." + FLAGS[_flag(arg)])
            return module.main(list(argv))
    raise SystemExit("no evaluation flag given")


def hide_arguments(parser):
    """parser, with argparse's usage errors cut before the first argument they quote: argparse repeats what it rejects
    (a mistyped flag and the value after it, a bad choice or number), and that can be a key."""
    def error(message):
        shown = re.split("['\"]", message)[0] if message.startswith("argument ") else message.split(":")[0]
        parser.print_usage(sys.stderr)
        parser.exit(2, "{}: error: {} (the arguments are not shown)\n".format(parser.prog, shown.rstrip(": ")))
    parser.error = error
    return parser


def check_output(path, folder=False):
    """An OSError when no file (folder=True: no folder) can be made at `path`: asked before the work, it makes nothing."""
    path = Path(path)
    there = next((p for p in (path, *path.parents) if p.exists()), None)
    if there is None or there.is_dir() != (folder or there != path):
        raise OSError("cannot write to {}: {}".format(path, "no such drive" if there is None else "{} is {}".format(
            there, "a directory" if there.is_dir() else "not a directory")))
