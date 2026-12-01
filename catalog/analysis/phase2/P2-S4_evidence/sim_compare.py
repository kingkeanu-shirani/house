"""What compare P2-S2 -> P2-S4 says once a sign-off file is committed (P2-S4 merge gate): tier1_gate's own compare
with the committed signoffs/P2-S4.json read from SIGNOFF instead (nothing written; the gate reads only git HEAD).

usage: python sim_compare.py SIGNOFF.json [compare args ...]"""
import sys

sys.path.insert(0, "C:/Users/keanu/OneDrive/Desktop/house_ai/tools/orchestration")
import tier1_gate as G  # noqa: E402

path, args = sys.argv[1], sys.argv[2:]
real = G.trusted_json


def trusted_json(root, rel):
    if rel.startswith(G.SIGNOFF_DIR + "/") and rel.endswith("P2-S4.json"):
        import json
        with open(path, encoding="utf-8") as f:
            return json.load(f), "simulated from " + path
    return real(root, rel)


G.trusted_json = trusted_json
sys.exit(G.main(["compare"] + args))
