"""tools/fuzz.py --coverage: a pass-2 walk puts the spec's domain's actions first whatever ran before it in the process.

P2-S4 merge gate (Known gaps, Requests): coverage_pass2 called _domain_first before _spec_env loaded the domains, so
the first walk of each fresh pool worker saw no owners, ordered its focus differently, and G6's coverage depended on
the worker count."""
import importlib.util
import json
import random
import subprocess
import sys
import unittest
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# a fresh interpreter (a pool worker before its first job): nothing has loaded the domains yet
COLD = ("import json, random, sys; sys.path.insert(0, sys.argv[1]); from tools import fuzz; "
        "focus, domain = json.load(sys.stdin); "
        "print(json.dumps(fuzz._domain_first(random.Random('walk'), focus, domain)))")


def _fuzz():
    spec = importlib.util.spec_from_file_location("house_ai_fuzz_order", str(ROOT / "tools" / "fuzz.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class DomainFirstOrderTests(unittest.TestCase):
    def test_a_fresh_process_orders_a_walk_as_a_warm_one(self):
        from house_sim.kernel import plugins
        fuzz = _fuzz()
        plugins.load_domains()
        owners = {name: str(mod) for (kind, name), mod in plugins.OWNERS.items() if kind == "action"}
        focus = sorted(owners)
        counts = Counter(mod.split(".")[2] for mod in owners.values() if mod.startswith("house_sim.systems."))
        if not counts:
            self.skipTest("no domain owns an action in this domain set")
        domain = counts.most_common(1)[0][0]
        own = {a for a in focus if ".systems.{}.".format(domain) in owners[a]}
        warm = fuzz._domain_first(random.Random("walk"), focus, domain)
        self.assertEqual(set(warm[:len(own)]), own)     # the domain's own actions first: the order the walk needs
        proc = subprocess.run([sys.executable, "-c", COLD, str(ROOT)], input=json.dumps([focus, domain]),
                              capture_output=True, text=True, encoding="utf-8", cwd=str(ROOT), timeout=300)
        self.assertEqual(proc.returncode, 0, proc.stderr[-2000:])
        self.assertEqual(json.loads(proc.stdout.strip().splitlines()[-1]), warm)


if __name__ == "__main__":
    unittest.main()
