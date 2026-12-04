"""The rerun of a domain-fallback test without its owning domain, shared by the test files that have such a test."""
import os
import subprocess
import sys
from pathlib import Path

from house_sim.kernel.plugins import domain_modules, enabled_domains

ROOT = Path(__file__).resolve().parents[1]


def rerun_without(test, *owners):
    """Run test in a child process whose HOUSE_SIM_DOMAINS leaves owners out of this run's domains: a path this domain
    takes only while another domain is absent is then tested in CI too, which loads every domain."""
    only = enabled_domains()
    # owners left out and still in charge (the child): fail, as a rerun would recurse with the same domains for ever
    test.assertTrue(only is None or only & set(owners), "{} still own this path with HOUSE_SIM_DOMAINS={}".format(
        " / ".join(owners), os.environ.get("HOUSE_SIM_DOMAINS")))
    env = dict(os.environ, HOUSE_SIM_DOMAINS=",".join(d for d in domain_modules() if d not in owners))
    module = Path(sys.modules[type(test).__module__].__file__).stem
    name = ".".join(["tests", module] + test.id().split(".")[-2:])
    proc = subprocess.run([sys.executable, "-m", "unittest", name], cwd=str(ROOT), env=env, capture_output=True,
                          text=True, timeout=600)
    test.assertEqual((proc.returncode, proc.stderr.strip().splitlines()[-1:]), (0, ["OK"]), proc.stderr[-3000:])
