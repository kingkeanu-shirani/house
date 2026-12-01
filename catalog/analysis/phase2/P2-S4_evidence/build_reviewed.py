"""Gather the run-B packages' catalog_id reviewed rows (the first signature) into catalog/analysis/phase2/P2-S4_reviewed.json.
The union package P2-S3+P2-S4 reads only handoff_P2-S3.md / handoff_P2-S4.md, so the members' rows need --reviewed FILE.
Golden rows are left out: they count only from a package owning tests/data/room_golden.json (none here).
usage: python build_reviewed.py [EXTRA_ROWS.json]   (extra rows: ones this merge adds after its own A/B)"""
import glob
import json
import sys
from pathlib import Path

ROOT = Path("C:/Users/keanu/OneDrive/Desktop/house_ai")
P2 = ROOT / "catalog/analysis/phase2"
rows = []
for f in sorted(glob.glob(str(P2 / "WP-D_*_reviewed.json"))):
    for r in json.loads(Path(f).read_text(encoding="utf-8")):
        if r.get("kind") != "golden" and r.get("catalog_id"):
            rows.append(dict(r, source=Path(f).name))
for extra in sys.argv[1:]:
    rows += json.loads(Path(extra).read_text(encoding="utf-8"))
out = P2 / "P2-S4_reviewed.json"
with open(out, "w", encoding="utf-8", newline="\n") as fh:
    json.dump(rows, fh, indent=1)
    fh.write("\n")
print(len(rows), "rows ->", out)
for r in rows:
    print(" ", r["catalog_id"], r["seeds"], r["mode"], r.get("package"))
