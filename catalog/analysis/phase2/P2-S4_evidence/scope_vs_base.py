"""G10 by hand: files changed since a base commit (committed after it, staged, unstaged) plus untracked files,
judged against the union scope of the given packages (tier1_gate's own matcher and committed rules).

usage: python scope_vs_base.py BASE PKG[+PKG] [--json OUT]
"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path("C:/Users/keanu/OneDrive/Desktop/house_ai")
sys.path.insert(0, str(ROOT / "tools" / "orchestration"))
import tier1_gate as G  # noqa: E402


def git(*args):
    return subprocess.run(["git", "-C", str(ROOT)] + list(args), capture_output=True, text=True,
                          check=True).stdout.splitlines()


def main():
    base, pkgs = sys.argv[1], sys.argv[2].split("+")
    out = sys.argv[sys.argv.index("--json") + 1] if "--json" in sys.argv else None
    changed = set(git("diff", "--name-only", base)) | set(git("ls-files", "--others", "--exclude-standard"))
    pol = G.policy_for(pkgs)
    allowed = list(pol["files"])
    for pid in pkgs:
        for name in [pid] + G.packages()[pid]["aka"] + G.package_members(pid):
            allowed.append("{}/handoff_{}.md".format(G.HANDOFF_DIR, G.gate_dirname(name)))
            allowed.append("{}/{}/*".format(G.GATE_DIR, G.gate_dirname(name)))
    allowed.append("{}/P2-S4/*".format(G.GATE_DIR))
    outside, policy_files = [], []
    for f in sorted(changed):
        is_policy = G.match_any(f, G.rules()["policy_files"])
        if G.match_any(f, allowed) and (not is_policy or pol.get("policy")):
            continue
        outside.append(f)
    # who committed each outside file since base (6a9e3e8 is the owner's partial commit of this run)
    rows = []
    for f in outside:
        log = git("log", "--format=%h", base + "..HEAD", "--", f)
        dirty = bool(git("status", "--porcelain", "--", f))
        rows.append({"file": f, "commits": log, "dirty": dirty})
    res = {"base": base, "packages": pkgs, "changed": len(changed), "outside": rows}
    print("{} changed since {} (+untracked); {} outside {}".format(len(changed), base, len(outside), "+".join(pkgs)))
    for r in rows:
        print("  ", r["file"], r["commits"], "dirty" if r["dirty"] else "")
    if out:
        with open(out, "w", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(res, indent=1) + "\n")


main()
